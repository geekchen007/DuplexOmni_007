"""Mixed production must send real audio to Doubao, without a Qwen dependency."""

import asyncio
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from server import database as db
from server.config import get_settings
from server.hybrid_service import HybridService
from server.schemas import TaskCreate
from server.seeduplex_service import VoiceTurnResult


def test_hybrid_uses_doubao_audio_and_keeps_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PIPELINE_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_ENV_FILE", str(tmp_path / "absent.env"))
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    get_settings.cache_clear()
    db.init_db()
    calls: list[dict] = []

    class FakeDoubao:
        configured = True

        def status(self) -> dict:
            return {"model": "1.2.6.1", "voice": "doubao-test", "protocol": "seeduplex-wss"}

        async def speak_greeting(
            self, *, text: str, output_wav: Path, instructions: str
        ) -> VoiceTurnResult:
            assert "豆包" in text
            return self._result(output_wav, "", text)

        async def transcribe_and_reply(
            self, *, input_wav: Path, output_wav: Path,
            instructions: str, history: list[dict],
        ) -> VoiceTurnResult:
            samples, rate = sf.read(input_wav)
            assert rate == 16_000
            assert len(samples) > 0
            calls.append({"history": history, "instructions": instructions})
            return self._result(output_wav, "我想去杭州旅行。", "你准备什么时候去杭州？")

        def _result(self, path: Path, user: str, assistant: str) -> VoiceTurnResult:
            path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(path, np.ones(24_000) * 0.1, 24_000, subtype="PCM_16")
            return VoiceTurnResult(user, assistant, b"\0" * 48_000, True, 5, "doubao-log", 1000)

    async def exercise() -> None:
        service = HybridService(FakeDoubao())
        task = db.create_task(TaskCreate(mode="混合生产").model_dump())
        opened = await service.start(task["id"])
        sid = opened["session_id"]
        source = tmp_path / "user.wav"
        sf.write(source, np.ones(12_000) * 0.2, 24_000, subtype="PCM_16")
        first = await service.turn(
            sid, turn_id="one", input_wav=source, start_ms=1200,
            kind="normal", playback=[{
                "reply_id": opened["reply"]["id"], "start_ms": 0,
                "played_ms": 1000, "reason": "ended",
            }],
        )
        assert first["user_text"] == "我想去杭州旅行。"
        await service.turn(
            sid, turn_id="two", input_wav=source, start_ms=3000,
            kind="normal", playback=[{
                "reply_id": first["reply"]["id"], "start_ms": 1800,
                "played_ms": 1000, "reason": "ended",
            }],
        )
        assert len(calls) == 2
        assert calls[1]["history"] == [
            {"role": "user", "text": "我想去杭州旅行。"},
            {"role": "assistant", "text": "你准备什么时候去杭州？"},
        ]
        meta = db.get_session(sid)["model_meta"]
        assert meta["provider"] == "doubao-seeduplex"
        assert meta["speech_model"] == "1.2.6.1"
        assert meta["hybrid_state"]["replies"][1]["logid"] == "doubao-log"

    try:
        asyncio.run(exercise())
    finally:
        get_settings.cache_clear()
