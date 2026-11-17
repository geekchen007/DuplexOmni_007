"""Checks for the Seeduplex speech adapter and voice upload route."""

from __future__ import annotations

import base64
import asyncio
import io
import json
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.config import get_settings
from server.seeduplex_service import (
    SeeduplexService,
    VoiceTurnAccumulator,
    VoiceTurnResult,
    SeeduplexError,
)


def make_wav_bytes(seconds: float = 0.2) -> bytes:
    """Create a small mono PCM WAV suitable for multipart upload tests."""
    stream = io.BytesIO()
    sample_rate = 16_000
    samples = np.zeros(round(sample_rate * seconds), dtype=np.int16)
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(samples.tobytes())
    return stream.getvalue()


def test_accumulator_uses_latest_cumulative_text_events() -> None:
    accumulator = VoiceTurnAccumulator()
    accumulator.observe(
        {
            "type": "conversation.item.input_audio_transcription.delta",
            "delta": "新年",
        }
    )
    accumulator.observe(
        {
            "type": "conversation.item.input_audio_transcription.delta",
            "delta": "新年快乐",
        }
    )
    accumulator.observe(
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "text": "新年快乐，万事顺遂。",
        }
    )
    accumulator.observe({"type": "response.output_text.delta", "delta": "新年"})
    accumulator.observe({"type": "response.output_text.delta", "delta": "新年好呀"})

    result = accumulator.result()

    assert result.input_text == "新年快乐，万事顺遂。"
    assert result.assistant_text == "新年好呀"


def test_accumulator_collects_audio_deltas() -> None:
    accumulator = VoiceTurnAccumulator()
    accumulator.observe(
        {
            "type": "response.output_audio.delta",
            "delta": base64.b64encode(b"first").decode("ascii"),
        }
    )
    accumulator.observe(
        {
            "type": "response.output_audio.delta",
            "delta": base64.b64encode(b"second").decode("ascii"),
        }
    )
    accumulator.observe({"type": "response.output_audio.done"})

    result = accumulator.result()

    assert result.audio == b"firstsecond"
    assert result.audio_done is True


def test_seeduplex_status_reports_protocol_without_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file = tmp_path / "doubao.env"
    env_file.write_text("ARK_API_KEY=secret-value\n", encoding="utf-8")
    monkeypatch.setenv("DOUBAO_ENV_FILE", str(env_file))

    status = SeeduplexService().status()

    assert status["configured"] is True
    assert status["api_host"] == "openspeech.bytedance.com"
    assert status["model"] == "1.2.6.1"
    assert "secret-value" not in repr(status)


def test_native_greeting_context_and_transcription_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from server import seeduplex_service

    sent: list[dict] = []
    test_key = "sensitive-test-key"

    class FakeSocket:
        def __init__(self) -> None:
            self.queue = asyncio.Queue()
            self.response = SimpleNamespace(headers={"X-Tt-Logid": "test-log"})
            self.input_sent = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def send(self, payload: str) -> None:
            event = json.loads(payload)
            sent.append(event)
            kind = event["type"]
            if kind == "session.create":
                await self.queue.put({"type": "session.created"})
            elif kind == "session.close":
                await self.queue.put({"type": "session.closed"})
            elif kind == "speech_text_buffer.commit" or (
                kind == "input_audio_buffer.append" and not self.input_sent
            ):
                self.input_sent = True
                if event.get("text") == "cause-error":
                    await self.queue.put({"type": "error", "message": test_key})
                    return
                await self.queue.put({
                    "type": "conversation.item.input_audio_transcription.completed",
                    "text": "嗯",
                })
                await self.queue.put({"type": "response.output_text.done", "text": "好的。"})
                await self.queue.put({
                    "type": "response.output_audio.delta",
                    "delta": base64.b64encode(b"\0" * 9600).decode(),
                })
                await self.queue.put({"type": "response.output_audio.done"})

        async def recv(self) -> str:
            return json.dumps(await self.queue.get())

    async def no_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(seeduplex_service, "connect", lambda *a, **kw: FakeSocket())
    monkeypatch.setattr(seeduplex_service.asyncio, "sleep", no_sleep)
    service = SeeduplexService(SimpleNamespace(api_key=test_key))

    async def exercise() -> None:
        greeting = await service.speak_greeting(
            text="你好，我是豆包。", output_wav=tmp_path / "greeting.wav",
            instructions="中文问候",
        )
        assert greeting.assistant_text == "你好，我是豆包。"
        assert any(event["type"] == "speech_text_buffer.commit" for event in sent)
        assert not any(event["type"] == "input_audio_buffer.append" for event in sent)
        sent.clear()
        source = tmp_path / "input.wav"
        source.write_bytes(make_wav_bytes(0.02))
        history = [{"role": "user", "text": "你好"}, {"role": "assistant", "text": "你好呀"}]
        result = await service.transcribe_and_reply(
            input_wav=source, output_wav=tmp_path / "unused.wav",
            instructions="只转写附和", history=history, transcription_only=True,
        )
        assert result.input_text == "嗯"
        assert not (tmp_path / "unused.wav").exists()
        assert any(event["type"] == "response.cancel" for event in sent)
        create = next(event for event in sent if event["type"] == "session.create")
        assert create["session"]["dialog"]["dialog_context"] == history
        with pytest.raises(SeeduplexError) as failure:
            await service.speak_greeting(
                text="cause-error", output_wav=tmp_path / "error.wav",
                instructions="test",
            )
        assert test_key not in str(failure.value)
        assert "[REDACTED]" in str(failure.value)

    asyncio.run(exercise())


def test_spring_voice_upload_returns_audio_and_judgment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from server import spring_api

    monkeypatch.setenv("PIPELINE_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("DOUBAO_ENV_FILE", str(tmp_path / "missing.env"))
    get_settings.cache_clear()

    class FakeSeeduplex:
        def status(self) -> dict:
            return {
                "configured": True,
                "api_host": "openspeech.bytedance.com",
                "model": "1.2.6.1",
            }

        async def transcribe_and_reply(
            self,
            *,
            input_wav: Path,
            output_wav: Path,
            instructions: str,
        ) -> VoiceTurnResult:
            assert input_wav.exists()
            assert instructions
            sf.write(output_wav, np.zeros(2400, dtype=np.float32), 24_000)
            return VoiceTurnResult(
                input_text="阿拉今朝一道去白相",
                assistant_text="一开口就有年味。",
                audio=output_wav.read_bytes(),
                audio_done=True,
                event_count=5,
                logid="test-logid",
                duration_ms=100,
            )

    monkeypatch.setattr(spring_api, "SeeduplexService", FakeSeeduplex)
    app = FastAPI()
    app.include_router(spring_api.router)
    client = TestClient(app)

    response = client.post(
        "/api/spring/voice",
        data={"mode": "dialect", "hint": "家里包春卷"},
        files={"file": ("voice.wav", make_wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["user_text"] == "阿拉今朝一道去白相"
    assert payload["result"]["region"] == "江浙沪吴语文化区"
    assert payload["source"] == "seeduplex"
    assert payload["reply_url"].endswith("/reply.wav")
    assert payload["logid"] == "test-logid"
    assert payload["reply_duration_ms"] == 100
    assert "secret-value" not in response.text
    media_root = tmp_path / "runtime"
    reply_path = media_root / payload["reply_url"].lstrip("/")
    assert reply_path.exists()
    assert not (reply_path.parent / "input.wav").exists()
    assert not (reply_path.parent / "input_16k.wav").exists()
    get_settings.cache_clear()

