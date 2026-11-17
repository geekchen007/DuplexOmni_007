"""Volcengine Doubao Seeduplex real-time dialogue adapter."""

from __future__ import annotations

import asyncio
import base64
import json
import wave
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlparse
from uuid import uuid4

from websockets.asyncio.client import connect

from server.doubao_service import load_doubao_settings


DEFAULT_SEEDUPLEX_URL = (
    "wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue"
)
DEFAULT_SEEDUPLEX_MODEL = "1.2.6.1"
DEFAULT_SEEDUPLEX_VOICE = "zh_female_vv_jupiter_bigtts"
FRAME_BYTES = 640
FRAME_INTERVAL_SECONDS = 0.020


class SeeduplexError(RuntimeError):
    """Raised when the Seeduplex connection or event stream fails."""


@dataclass(frozen=True)
class VoiceTurnResult:
    """Normalized text and audio returned for one speech turn."""

    input_text: str
    assistant_text: str
    audio: bytes
    audio_done: bool
    event_count: int
    logid: str = ""
    duration_ms: int = 0


class VoiceTurnAccumulator:
    """Merge Seeduplex cumulative text events and audio chunks."""

    def __init__(self) -> None:
        self.input_delta = ""
        self.input_text = ""
        self.output_delta = ""
        self.output_text = ""
        self.audio = bytearray()
        self.audio_done = False
        self.event_count = 0

    def observe(self, event: dict[str, Any]) -> None:
        """Consume one JSON event from the Seeduplex stream."""
        self.event_count += 1
        event_type = event.get("type")
        if event_type == "error":
            raise SeeduplexError(json.dumps(event, ensure_ascii=False)[:800])
        if event_type == "conversation.item.input_audio_transcription.delta":
            self.input_delta = str(event.get("delta", ""))
        elif event_type == "conversation.item.input_audio_transcription.completed":
            self.input_text = str(event.get("text", ""))
        elif event_type == "response.output_text.delta":
            self.output_delta = str(event.get("delta", ""))
        elif event_type == "response.output_text.done":
            self.output_text = str(event.get("text", ""))
        elif event_type == "response.output_audio.delta":
            try:
                self.audio.extend(base64.b64decode(event.get("delta", "")))
            except (ValueError, TypeError) as exc:
                raise SeeduplexError("invalid output audio chunk") from exc
        elif event_type == "response.output_audio.done":
            self.audio_done = True

    def result(self) -> VoiceTurnResult:
        """Return the best available final text and collected audio."""
        return VoiceTurnResult(
            input_text=(self.input_text or self.input_delta).strip(),
            assistant_text=(self.output_text or self.output_delta).strip(),
            audio=bytes(self.audio),
            audio_done=self.audio_done,
            event_count=self.event_count,
        )


class SeeduplexService:
    """Run one WAV turn through the Seeduplex WebSocket API."""

    def __init__(self, settings: Any | None = None) -> None:
        self.settings = settings or load_doubao_settings()
        self.url = (
            getattr(self.settings, "wss_url", "")
            or DEFAULT_SEEDUPLEX_URL
        )
        self.model = DEFAULT_SEEDUPLEX_MODEL
        self.voice = getattr(
            self.settings,
            "voice",
            DEFAULT_SEEDUPLEX_VOICE,
        )

    @property
    def configured(self) -> bool:
        return bool(self.settings.api_key and self.url)

    def status(self) -> dict[str, Any]:
        """Expose protocol metadata without leaking the API key."""
        return {
            "configured": self.configured,
            "api_host": urlparse(self.url).hostname if self.configured else None,
            "model": self.model,
            "voice": self.voice,
            "protocol": "seeduplex-wss",
        }

    @asynccontextmanager
    async def open_stream(
        self, *, instructions: str,
        history: list[dict[str, str]] | None = None,
    ) -> AsyncIterator[tuple[Any, dict[str, Any], str]]:
        """Keep one native session open for concurrent audio send and receive."""
        if not self.configured:
            raise SeeduplexError("Seeduplex is not configured")
        async with connect(
            self.url, additional_headers={"X-Api-Key": self.settings.api_key},
            open_timeout=15, close_timeout=5, max_size=8 * 1024 * 1024,
        ) as websocket:
            config = {
                "model": self.model, "instructions": instructions[:4000],
                "audio": {
                    "input": {"format": {"type": "pcm", "rate": 16_000}},
                    "output": {
                        "format": {"type": "pcm_s16le", "rate": 24_000},
                        "voice": self.voice,
                    },
                },
            }
            if history:
                config["dialog"] = {"dialog_context": history}
            await self._send(websocket, "session.create", session=config)
            created = await asyncio.wait_for(
                self._wait_for(websocket, "session.created"), timeout=15
            )
            logid = str(websocket.response.headers.get("X-Tt-Logid") or "")
            yield websocket, created, logid

    async def transcribe_and_reply(
        self,
        *,
        input_wav: Path,
        output_wav: Path,
        instructions: str,
        history: list[dict[str, str]] | None = None,
        transcription_only: bool = False,
    ) -> VoiceTurnResult:
        """Send 16 kHz PCM audio and persist the returned 24 kHz WAV."""
        return await self._exchange(
            pcm=_read_pcm16(input_wav), output_wav=output_wav,
            instructions=instructions, history=history,
            transcription_only=transcription_only,
        )

    async def speak_greeting(
        self, *, text: str, output_wav: Path, instructions: str,
    ) -> VoiceTurnResult:
        """Use the native greeting event, without fabricated human audio."""
        if not text.strip() or len(text) > 350:
            raise SeeduplexError("greeting must contain 1 to 350 characters")
        result = await self._exchange(
            pcm=None, output_wav=output_wav, instructions=instructions,
            greeting=text.strip(),
        )
        return replace(result, assistant_text=text.strip())

    async def _exchange(
        self, *, pcm: bytes | None, output_wav: Path, instructions: str,
        history: list[dict[str, str]] | None = None,
        greeting: str | None = None,
        transcription_only: bool = False,
    ) -> VoiceTurnResult:
        if not self.configured:
            raise SeeduplexError("Seeduplex is not configured")
        if history and (
            len(history) > 40 or len(history) % 2
            or any(item.get("role") != ("user" if index % 2 == 0 else "assistant")
                   for index, item in enumerate(history))
        ):
            raise SeeduplexError("history must contain up to 20 user/assistant pairs")
        accumulator = VoiceTurnAccumulator()
        logid = ""
        try:
            async with self.open_stream(
                instructions=instructions, history=history
            ) as (websocket, _created, logid):
                async def upload() -> None:
                    if greeting is not None:
                        await self._send(websocket, "input_audio_mute.commit")
                        await self._send(
                            websocket, "speech_text_buffer.commit", text=greeting
                        )
                        return
                    clip = (pcm or b"") + bytes(60 * FRAME_BYTES)
                    for start in range(0, len(clip), FRAME_BYTES):
                        frame = clip[start : start + FRAME_BYTES].ljust(
                            FRAME_BYTES,
                            b"\0",
                        )
                        await self._send(
                            websocket,
                            "input_audio_buffer.append",
                            audio=base64.b64encode(frame).decode("ascii"),
                        )
                        await asyncio.sleep(FRAME_INTERVAL_SECONDS)
                    await self._send(websocket, "input_audio_mute.commit")

                async def collect() -> None:
                    while not accumulator.audio_done:
                        event = json.loads(await websocket.recv())
                        accumulator.observe(event)
                        if transcription_only and event.get("type") == (
                            "conversation.item.input_audio_transcription.completed"
                        ):
                            break

                timeout = max(20, len(pcm or b"") / 32_000 + 25)
                async with asyncio.timeout(timeout):
                    async with asyncio.TaskGroup() as group:
                        group.create_task(upload())
                        group.create_task(collect())

                if transcription_only:
                    await self._send(websocket, "response.cancel")

                await self._send(websocket, "session.close")
                try:
                    await asyncio.wait_for(
                        self._wait_for(websocket, "session.closed"),
                        timeout=5,
                    )
                except TimeoutError:
                    pass
        except Exception as exc:
            cause = exc
            while isinstance(cause, ExceptionGroup) and cause.exceptions:
                cause = cause.exceptions[0]
            if isinstance(cause, SeeduplexError):
                detail = str(cause).replace(self.settings.api_key, "[REDACTED]")
            else:
                code = getattr(getattr(cause, "response", None), "status_code", None)
                detail = type(cause).__name__ + (f" HTTP {code}" if code else "")
            raise SeeduplexError(f"Seeduplex request failed: {detail}") from exc

        result = replace(
            accumulator.result(),
            logid=logid,
            duration_ms=round(len(accumulator.audio) / 48),
        )
        if not result.audio and not transcription_only:
            raise SeeduplexError("Seeduplex returned no output audio")
        if result.audio:
            output_wav.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(output_wav), "wb") as output:
                output.setparams((1, 2, 24_000, 0, "NONE", "not compressed"))
                output.writeframes(result.audio)
        return result

    @staticmethod
    async def _send(
        websocket: Any,
        event_type: str,
        **fields: Any,
    ) -> None:
        await websocket.send(
            json.dumps(
                {
                    "type": event_type,
                    "event_id": uuid4().hex,
                    **fields,
                },
                ensure_ascii=False,
            )
        )

    @staticmethod
    async def _wait_for(
        websocket: Any,
        event_type: str,
    ) -> dict[str, Any]:
        while True:
            event = json.loads(await websocket.recv())
            if event.get("type") == "error":
                raise SeeduplexError(
                    json.dumps(event, ensure_ascii=False)[:800]
                )
            if event.get("type") == event_type:
                return event


def _read_pcm16(path: Path) -> bytes:
    try:
        with wave.open(str(path), "rb") as source:
            params = (
                source.getnchannels(),
                source.getsampwidth(),
                source.getframerate(),
            )
            if params != (1, 2, 16_000):
                raise SeeduplexError(
                    "input must be mono 16 kHz 16-bit PCM WAV"
                )
            pcm = source.readframes(source.getnframes())
    except (OSError, wave.Error) as exc:
        raise SeeduplexError("cannot read input WAV") from exc
    if not pcm:
        raise SeeduplexError("input WAV is empty")
    return pcm

