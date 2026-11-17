"""Bounded, serialized HTTP capture for real human/AI conversations."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from weakref import WeakValueDictionary

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from server.audio import AudioError, normalize_to_wav
from server.config import get_settings
from server.hybrid_service import HybridError, HybridService, PlaybackRecord
from server.schemas import SessionGenerateRequest
from server.seeduplex_service import SeeduplexError, SeeduplexService


router = APIRouter(prefix="/api/hybrid", tags=["human-ai-capture"])
# shortcut: process-local locks; add shared locks before running multiple workers.
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


class FinishRequest(BaseModel):
    """All completed assistant playback intervals from the capture page."""

    playback: list[PlaybackRecord] = Field(default_factory=list, max_length=21)


@router.get("/status")
async def status() -> dict:
    """Expose the configured speech provider without credential values."""
    return {
        "provider": "doubao-seeduplex", **SeeduplexService().status(),
        "interaction_mode": "continuous_duplex",
        "input_sample_rate": 16_000, "output_sample_rate": 24_000,
    }


@router.post("/sessions", status_code=201)
async def start(payload: SessionGenerateRequest) -> dict:
    """Start an AI-led session without synthesizing any user speech."""
    try:
        return await HybridService().start(payload.task_id)
    except HybridError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (AudioError, SeeduplexError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/turn")
async def turn(
    session_id: str,
    file: UploadFile = File(...),
    turn_id: str = Form(..., pattern=r"^[A-Za-z0-9_-]{1,64}$"),
    start_ms: int = Form(..., ge=0, le=600_000),
    kind: str = Form(..., pattern=r"^(normal|backchannel|interruption|interjection)$"),
    playback_json: str = Form(default="[]", max_length=8000),
) -> dict:
    """Accept one microphone clip; retries reuse its original turn identifier."""
    async with _locks.setdefault(session_id, asyncio.Lock()):
        service = HybridService()
        try:
            service._load(session_id)
            playback = json.loads(playback_json)
            if not isinstance(playback, list):
                raise HybridError("播放记录必须是列表")
            suffix = Path(file.filename or "voice.webm").suffix.lower()
            if suffix not in {".webm", ".wav", ".mp3", ".m4a", ".ogg", ".mp4"}:
                raise HTTPException(status_code=415, detail="unsupported audio format")
            directory = get_settings().media_dir / "sessions" / session_id / "turns"
            directory.mkdir(parents=True, exist_ok=True)
            raw = directory / f"upload_{turn_id}{suffix}"
            normalized = directory / f"input_{turn_id}.wav"
            size = 0
            try:
                with raw.open("wb") as handle:
                    while chunk := await file.read(1024 * 1024):
                        size += len(chunk)
                        if size > 30 * 1024 * 1024:
                            raise HTTPException(status_code=413, detail="单段录音不超过 30 MB")
                        handle.write(chunk)
                if not size:
                    raise HybridError("录音文件为空")
                await asyncio.to_thread(normalize_to_wav, raw, normalized)
                return await service.turn(
                    session_id, turn_id=turn_id, input_wav=normalized,
                    start_ms=start_ms, kind=kind, playback=playback,
                )
            finally:
                raw.unlink(missing_ok=True)
                normalized.unlink(missing_ok=True)
        except (HybridError, json.JSONDecodeError, AudioError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except SeeduplexError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=503, detail="音频服务暂不可用，请保留本页录音并重试") from exc


@router.post("/sessions/{session_id}/finish")
async def finish(session_id: str, payload: FinishRequest) -> dict:
    """Build reviewable tracks, including partial and interrupted playback."""
    async with _locks.setdefault(session_id, asyncio.Lock()):
        try:
            return await asyncio.to_thread(
                HybridService().finish,
                session_id,
                playback=[item.model_dump() for item in payload.playback],
            )
        except (HybridError, AudioError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=503, detail="保存文件暂不可用，请保留本页并重试") from exc
