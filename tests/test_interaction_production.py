"""Behavior coverage and human/AI capture must be present in the audio data."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import database as db
from server.config import get_settings
from server.generator import GenerationError, _build_blueprint, _normalize_blueprint, _schedule_session, generate_session
from server.schemas import DialogueBlueprint, TaskCreate
from server.seeduplex_service import VoiceTurnResult


class FakeNativeSpeechMixin:
    """Adapt deterministic test speech to the native Seeduplex interface."""

    def status(self) -> dict:
        return {"model": "1.2.6.1", "voice": "fake", "protocol": "seeduplex-wss"}

    async def speak_greeting(
        self, *, text: str, output_wav: Path, instructions: str,
    ) -> VoiceTurnResult:
        await self.synthesize_wav(text, "fake", output_wav)
        return self._voice_result(output_wav, "", text)

    async def transcribe_and_reply(
        self, *, input_wav: Path, output_wav: Path, instructions: str,
        history: list[dict], transcription_only: bool = False,
    ) -> VoiceTurnResult:
        text = await self.transcribe(input_wav)
        if transcription_only:
            return VoiceTurnResult(text, "", b"", False, 2)
        reply = await self.chat_json(user=text)
        await self.synthesize_wav(reply["text"], "fake", output_wav)
        return self._voice_result(output_wav, text, reply["text"])

    def _voice_result(self, path: Path, user: str, assistant: str) -> VoiceTurnResult:
        samples, rate = sf.read(path)
        return VoiceTurnResult(
            user, assistant, np.zeros(len(samples), dtype=np.int16).tobytes(),
            True, 5, "fake-log", round(len(samples) * 1000 / rate),
        )


def _rich_dialogue() -> dict:
    turns = []
    for text, interaction, overlap in (
        ("我们可以先聊聊你周末最喜欢做的事情。", "normal", 0),
        ("嗯，你继续说。", "backchannel", 400),
        ("比如散步或者读书，都可以慢慢分享。", "normal", 0),
        ("等等，我想先聊聊旅行的经历。", "interruption", 900),
        ("好的，你想从哪一次旅行开始讲呢？", "normal", 0),
        ("插一句，城市旅行也可以吗？", "interjection", 800),
        ("当然可以，我们就从你喜欢的城市聊起。", "normal", 0),
        ("让我想一下，再告诉你。", "pause", 0),
    ):
        turns.append(
            {
                "actor": "assistant" if len(turns) % 2 == 0 else "user",
                "text": text,
                "interaction": interaction,
                "overlap_ms": overlap,
                "pause_ms": 900 if interaction == "pause" else 140,
            }
        )
    return {
        "title": "旅行闲聊",
        "context": "附和后打断换话题，再插问并思考。",
        "turns": turns,
        "events": [],
    }


def test_rich_profile_requires_audible_interactions() -> None:
    class FakeModel:
        async def chat_json(self, **kwargs: object) -> dict:
            return _rich_dialogue()

    blueprint = asyncio.run(
        _build_blueprint({"scenario": "助手主动引导旅行闲聊。", "behavior_profile": "rich"}, FakeModel())
    )
    assert {turn.interaction for turn in blueprint.turns} >= {
        "backchannel", "interruption", "interjection", "pause"
    }
    assert {event.type for event in blueprint.events} >= {
        "backchannel", "interruption", "interjection", "pause"
    }


def test_rich_profile_rejects_plain_alternating_dialogue() -> None:
    class PlainModel:
        async def chat_json(self, **kwargs: object) -> dict:
            raw = _rich_dialogue()
            for turn in raw["turns"]:
                turn["interaction"] = "normal"
                turn["overlap_ms"] = 0
            raw["events"] = [
                {"type": "confirmation", "turn_index": 1, "expected_action": "hold"}
            ]
            return raw

    with pytest.raises(GenerationError):
        asyncio.run(_build_blueprint({"scenario": "旅行闲聊。", "behavior_profile": "rich"}, PlainModel()))


def test_rich_audio_has_overlap_cutoff_and_waiting_gap(tmp_path: Path) -> None:
    blueprint = DialogueBlueprint.model_validate(_normalize_blueprint(_rich_dialogue()))
    rendered = [
        {"index": index, "actor": turn.actor, "text": turn.text,
         "duration_ms": 2000, "samples": np.ones(48_000) * 0.2, "voice": "test"}
        for index, turn in enumerate(blueprint.turns)
    ]
    manifest, events = _schedule_session("rich", blueprint, rendered, tmp_path)
    turns = manifest["turns"]
    assert turns[1]["start_ms"] < turns[0]["end_ms"]
    assert turns[0]["duration_ms"] == 2000
    for index in (3, 5):
        assert turns[index - 1]["end_ms"] == turns[index]["start_ms"] + 200
        assert turns[index - 1]["duration_ms"] < 2000
    assert turns[7]["start_ms"] - turns[6]["end_ms"] >= 800
    assert len(events) == 4


@pytest.fixture()
def capture_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate all recordings and model calls from the user's data."""
    monkeypatch.setenv("PIPELINE_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_ENV_FILE", str(tmp_path / "missing.env"))
    get_settings.cache_clear()
    db.init_db()
    yield tmp_path
    get_settings.cache_clear()


def test_hybrid_never_uses_full_synthetic_generation(capture_runtime: Path) -> None:
    task = db.create_task(TaskCreate(mode="混合生产").model_dump())
    with pytest.raises(GenerationError, match="真人.*AI|交互"):
        asyncio.run(generate_session(task["id"]))


def test_hybrid_tracks_use_only_reported_playback(capture_runtime: Path) -> None:
    from server.hybrid_service import HybridError, HybridService

    class FakeModel(FakeNativeSpeechMixin):
        configured = True

        async def chat_json(self, **kwargs: object) -> dict:
            return {"text": "你周末最想聊些什么？"}

        async def synthesize_wav(self, text: str, voice: str, path: Path) -> Path:
            path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(path, np.ones(48_000) * 0.2, 24_000, subtype="PCM_16")
            return path

        async def transcribe(self, path: Path) -> str:
            return "等等，我想聊旅行。"

    async def exercise() -> None:
        service = HybridService(FakeModel())
        task = db.create_task(TaskCreate(mode="混合生产").model_dump())
        started = await service.start(task["id"])
        session_id = started["session_id"]
        first = started["reply"]
        user_wav = capture_runtime / "input.wav"
        sf.write(user_wav, np.ones(12_000) * 0.3, 24_000, subtype="PCM_16")
        reply = await service.turn(
            session_id,
            turn_id="turn_one",
            input_wav=user_wav,
            start_ms=650,
            kind="interruption",
            playback=[{"reply_id": first["id"], "start_ms": 0, "played_ms": 700, "reason": "interruption"}],
        )
        assert reply["reply"] is not None
        second = reply["reply"]
        duplicate = await service.turn(
            session_id, turn_id="turn_one", input_wav=user_wav,
            start_ms=650, kind="interruption", playback=[],
        )
        assert duplicate["reply"]["id"] == second["id"]
        with pytest.raises(HybridError, match="缺少助手播放记录"):
            service.finish(session_id, playback=[])
        with pytest.raises(HybridError, match="超出"):
            service.finish(session_id, playback=[{
                "reply_id": second["id"], "start_ms": 1600,
                "played_ms": 9999, "reason": "finish",
            }])
        result = service.finish(
            session_id,
            playback=[{"reply_id": second["id"], "start_ms": 1600, "played_ms": 1000, "reason": "finish"}],
        )
        assert result["origin"] == "hybrid"
        assert result["status"] == "in_review"
        assert len([turn for turn in result["transcript"] if turn["actor"] == "user"]) == 1
        assert result["events"][0]["type"] == "interruption"
        assert result["events"][0]["details"]["trigger_source"] == "operator_button"
        samples, _ = sf.read(capture_runtime / "media/sessions" / session_id / "assistant.wav")
        assert np.max(np.abs(samples[24_000:36_000])) == 0
        assert len(samples) == round(result["tracks"]["duration_ms"] * 24)
        repeated = service.finish(session_id, playback=[])
        assert repeated["manifest"]["manifest_hash"] == result["manifest"]["manifest_hash"]

    asyncio.run(exercise())


def test_hybrid_http_records_real_input_and_backchannel_does_not_generate_reply(
    capture_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from server import hybrid_api, hybrid_service

    class FakeModel(FakeNativeSpeechMixin):
        configured = True
        synthesis_texts: list[str] = []

        async def chat_json(self, **kwargs: object) -> dict:
            return {"text": "这是 AI 助手的真实回复。"}

        async def synthesize_wav(self, text: str, voice: str, path: Path) -> Path:
            self.synthesis_texts.append(text)
            path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(path, np.ones(24_000) * 0.2, 24_000, subtype="PCM_16")
            return path

        async def transcribe(self, path: Path) -> str:
            return "嗯，你继续说。"

    monkeypatch.setattr(hybrid_service, "SeeduplexService", FakeModel)
    monkeypatch.setattr(hybrid_api, "normalize_to_wav", lambda source, target: target.write_bytes(source.read_bytes()) or target)
    app = FastAPI()
    app.include_router(hybrid_api.router)
    task = db.create_task(TaskCreate(mode="混合生产").model_dump())
    wav = io.BytesIO()
    sf.write(wav, np.ones(7200) * 0.2, 24_000, format="WAV")
    with TestClient(app) as client:
        started = client.post("/api/hybrid/sessions", json={"task_id": task["id"]})
        assert started.status_code == 201
        sid = started.json()["session_id"]
        first = started.json()["reply"]["id"]
        result = client.post(
            f"/api/hybrid/sessions/{sid}/turn",
            data={"turn_id": "ack_one", "start_ms": 200, "kind": "backchannel"},
            files={"file": ("user.wav", wav.getvalue(), "audio/wav")},
        )
        assert result.status_code == 200
        assert result.json()["reply"] is None
        assert len(FakeModel.synthesis_texts) == 1
        reports = [{"reply_id": first, "start_ms": 0, "played_ms": 1000, "reason": "ended"}]
        done = client.post(f"/api/hybrid/sessions/{sid}/finish", json={"playback": reports})
        assert done.status_code == 200
        assert done.json()["events"][0]["actual_action"] == "continue"
        assert done.json()["events"][0]["status"] == "pending"
        repeated = client.post(f"/api/hybrid/sessions/{sid}/finish", json={"playback": reports})
        assert repeated.status_code == 200
        assert repeated.json()["manifest"]["manifest_hash"] == done.json()["manifest"]["manifest_hash"]
        invalid = client.post(
            f"/api/hybrid/sessions/{sid}/turn",
            data={"turn_id": "../bad", "start_ms": 0, "kind": "normal"},
            files={"file": ("user.wav", wav.getvalue(), "audio/wav")},
        )
        assert invalid.status_code == 422


def test_empty_asr_keeps_real_audio_and_marks_review_warning(capture_runtime: Path) -> None:
    from server.hybrid_service import HybridService

    class QuietModel(FakeNativeSpeechMixin):
        configured = True

        async def chat_json(self, **kwargs: object) -> dict:
            return {"text": "你想聊些什么呢？"}

        async def synthesize_wav(self, text: str, voice: str, path: Path) -> Path:
            path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(path, np.ones(12_000) * 0.2, 24_000)
            return path

        async def transcribe(self, path: Path) -> str:
            return ""

    async def exercise() -> None:
        service = HybridService(QuietModel())
        task = db.create_task(TaskCreate(mode="混合生产").model_dump())
        opened = await service.start(task["id"])
        sid = opened["session_id"]
        source = capture_runtime / "quiet.wav"
        sf.write(source, np.ones(2400) * 0.05, 24_000)
        result = await service.turn(
            sid, turn_id="quiet", input_wav=source, start_ms=100,
            kind="backchannel", playback=[],
        )
        assert result["user_text"] == ""
        done = service.finish(sid, playback=[{
            "reply_id": opened["reply"]["id"], "start_ms": 0,
            "played_ms": 500, "reason": "ended",
        }])
        user = next(turn for turn in done["transcript"] if turn["actor"] == "user")
        assert user["text"] == ""
        assert user["asr_warning"]
        assert done["events"][0]["status"] == "pending"
        assert (capture_runtime / "media/sessions" / sid / "turns/user_quiet.wav").exists()

    asyncio.run(exercise())
