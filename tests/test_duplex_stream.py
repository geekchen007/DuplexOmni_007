"""Continuous speech must remain bidirectional and preserve played audio."""

import asyncio
import base64
import json
import struct
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import database as db
from server.config import get_settings
from server.schemas import TaskCreate


@pytest.fixture()
def stream_task(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """Use temporary media and metadata, never the user's recordings."""
    monkeypatch.setenv("PIPELINE_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_ENV_FILE", str(tmp_path / "absent.env"))
    get_settings.cache_clear()
    db.init_db()
    yield db.create_task(TaskCreate(mode="混合生产").model_dump())
    get_settings.cache_clear()


def test_capture_uses_only_confirmed_played_prefix(stream_task: dict) -> None:
    from server.duplex_stream import DuplexCapture

    capture = DuplexCapture(stream_task, {"model": "test", "voice": "test"})
    capture.record_input(struct.pack("<d", 0) + np.ones(320, dtype="<i2").tobytes())
    messages = capture.provider_event({
        "type": "response.output_audio.delta",
        "delta": base64.b64encode((np.ones(2400, dtype="<i2") * 1000).tobytes()).decode(),
    })
    chunk = next(item for item in messages if item["type"] == "audio")
    capture.playback_reports([{
        "id": chunk["id"], "start_ms": 0, "played_samples": 1200,
        "reason": "provider_interrupt",
    }])
    result = capture.finish("user_end", last_chunk=chunk["id"])
    path = get_settings().media_dir / "sessions" / result["id"] / "assistant.wav"
    samples, rate = sf.read(path)
    assert rate == 24_000
    assert np.max(np.abs(samples[:1200])) > 0
    assert np.max(np.abs(samples[1200:])) == 0
    assert result["model_meta"]["capture_mode"] == "human_ai_streaming"
    assert result["status"] == "rework"  # No recognized human speech in this test.


def test_missing_playback_is_not_silently_counted_as_played(stream_task: dict) -> None:
    from server.duplex_stream import DuplexCapture

    capture = DuplexCapture(stream_task, {"model": "test"})
    capture.provider_event({
        "type": "response.output_audio.delta",
        "delta": base64.b64encode(b"\0" * 4800).decode(),
    })
    result = capture.finish("transport_error", last_chunk=1)
    assert result["status"] == "rework"
    assert result["model_meta"]["missing_playback_chunks"] == 1
    assert (get_settings().media_dir / "sessions" / result["id"] / "stream/assistant.pcm").exists()


def test_invalid_frames_and_playback_do_not_destroy_raw_capture(stream_task: dict) -> None:
    from server.duplex_stream import DuplexCapture, StreamError

    capture = DuplexCapture(stream_task, {"model": "test"})
    for packet in (b"wrong", struct.pack("<d", float("nan")) + bytes(640)):
        with pytest.raises(StreamError):
            capture.record_input(packet)
    capture.record_input(struct.pack("<d", 0) + bytes(640))
    with pytest.raises(StreamError):
        capture.record_input(struct.pack("<d", 0) + bytes(640))
    with pytest.raises(StreamError):
        capture.playback_reports([None])
    result = capture.finish("transport_error")
    assert result["status"] == "rework"
    assert result["model_meta"]["input_frames"] == 1


def test_interruption_drops_old_chunks_until_new_audio_starts(stream_task: dict) -> None:
    from server.duplex_stream import DuplexCapture

    capture = DuplexCapture(stream_task, {"model": "test"})
    capture.provider_event({"type": "response.output_audio.started", "response_id": "old"})
    capture.provider_event({"type": "conversation.item.input_audio_transcription.started"})
    delta = {"type": "response.output_audio.delta", "delta": base64.b64encode(bytes(4800)).decode()}
    assert capture.provider_event(delta) == []
    capture.provider_event({"type": "response.output_audio.started", "response_id": "new"})
    assert capture.provider_event({**delta, "response_id": "old"}) == []
    assert capture.provider_event(delta)[0]["type"] == "audio"
    assert capture.chunks[capture.chunk_id]["response_id"] == "new"
    capture.finish("transport_error")


def test_one_connection_streams_before_response_done_and_keeps_input_live(
    stream_task: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from server import duplex_stream

    connections = []
    upstream_messages = []

    class NativeSocket:
        def __init__(self) -> None:
            self.events = asyncio.Queue()
            self.seen_input = False

        async def send(self, text: str) -> None:
            event = json.loads(text)
            upstream_messages.append(event)
            kind = event["type"]
            if kind == "speech_text_buffer.commit":
                await self.events.put({"type": "response.output_audio.started", "reply_id": "old"})
                await self.events.put({"type": "response.output_audio.delta", "reply_id": "old", "delta": base64.b64encode(b"\0" * 4800).decode()})
            elif kind == "input_audio_buffer.append" and not self.seen_input:
                self.seen_input = True
                await self.events.put({"type": "conversation.item.input_audio_transcription.started", "item_id": "q1"})
                await self.events.put({"type": "conversation.item.input_audio_transcription.completed", "text": "等等，我想换个话题。"})
                await self.events.put({"type": "response.output_audio.started", "reply_id": "new"})
                await self.events.put({"type": "response.output_audio.delta", "reply_id": "new", "delta": base64.b64encode(b"\0" * 4800).decode()})
                await self.events.put({"type": "response.output_audio.done", "reply_id": "new"})
            elif kind == "session.close":
                await self.events.put({"type": "session.closed"})

        async def recv(self) -> str:
            return json.dumps(await self.events.get())

    class NativeProvider:
        configured = True
        settings = SimpleNamespace(api_key="private-test-key")

        def status(self) -> dict:
            return {"model": "1.2.6.1", "voice": "fake"}

        @asynccontextmanager
        async def open_stream(self, **kwargs):
            connections.append(kwargs)
            yield NativeSocket(), {"session": {"id": "native-one"}}, "test-log"

    monkeypatch.setattr(duplex_stream, "SeeduplexService", NativeProvider)
    app = FastAPI()
    app.include_router(duplex_stream.router)
    with TestClient(app) as client:
        with client.websocket_connect(f"/api/hybrid/stream/{stream_task['id']}") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready"
            first = ws.receive_json()
            while first["type"] != "audio":
                first = ws.receive_json()
            assert not any(item["type"] == "input_audio_buffer.commit" for item in upstream_messages)
            ws.send_bytes(struct.pack("<d", 50) + b"\0" * 640)
            interrupted = False
            while True:
                item = ws.receive_json()
                interrupted |= item["type"] == "interrupt"
                if item["type"] == "audio":
                    second = item
                    break
            assert interrupted
            assert len(connections) == 1
            ws.send_json({"type": "playback", "records": [
                {"id": first["id"], "start_ms": 0, "played_samples": 1200, "reason": "provider_interrupt"},
                {"id": second["id"], "start_ms": 100, "played_samples": 2400, "reason": "ended"},
            ]})
            ws.send_json({"type": "finish", "last_received_chunk": second["id"]})
            while True:
                saved = ws.receive_json()
                if saved["type"] == "saved":
                    break
            result = db.get_session(saved["session_id"])
            assert result["status"] == "in_review"
            assert result["model_meta"]["native_session_id"] == "native-one"
            assert any(event["type"] == "stream_interruption" for event in result["events"])
        with client.websocket_connect(f"/api/hybrid/stream/{stream_task['id']}") as dropped:
            partial = dropped.receive_json()
            while dropped.receive_json()["type"] != "audio":
                pass
        interrupted_session = db.get_session(partial["session_id"])
        assert interrupted_session["status"] == "rework"
        assert interrupted_session["model_meta"]["missing_playback_chunks"] == 1
