"""HTTP routes for the Spring Festival voice activity."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from server.audio import AudioError, normalize_to_wav
from server.config import get_settings
from server.seeduplex_service import SeeduplexError, SeeduplexService
from server.spring_service import (
    SpringActivityError,
    fallback_dialect,
    get_riddle,
    judge_riddle,
    start_riddle,
)


router = APIRouter(prefix="/api/spring", tags=["spring-festival"])
MAX_SPRING_UPLOAD_BYTES = 30 * 1024 * 1024


class DialectRequest(BaseModel):
    """Text produced by browser speech recognition or direct input."""

    transcript: str = Field(min_length=2, max_length=500)
    self_reported_hint: str = Field(default="", max_length=80)


class RiddleStartRequest(BaseModel):
    """Riddle IDs already shown in the current game."""

    exclude: list[str] = Field(default_factory=list, max_length=10)


class RiddleAnswerRequest(BaseModel):
    """One answer attempt for a known riddle."""

    round_id: str = Field(min_length=2, max_length=64)
    answer: str = Field(min_length=1, max_length=80)
    attempt: int = Field(default=1, ge=1, le=3)
    hints_used: int = Field(default=0, ge=0, le=2)


@router.get("/status")
async def status() -> dict:
    service = SeeduplexService()
    return {
        "service": "spring-voice-festival",
        **service.status(),
    }


@router.post("/dialect")
async def dialect_guess(payload: DialectRequest) -> dict:
    return fallback_dialect(payload.transcript, payload.self_reported_hint)


@router.post("/riddle/start")
async def riddle_start(payload: RiddleStartRequest) -> dict:
    return start_riddle(payload.exclude)


@router.post("/riddle/answer")
async def riddle_answer(payload: RiddleAnswerRequest) -> dict:
    try:
        return judge_riddle(
            payload.round_id,
            payload.answer,
            attempt=payload.attempt,
            hints_used=payload.hints_used,
        )
    except SpringActivityError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/voice")
async def voice_turn(
    file: UploadFile = File(...),
    mode: Literal["dialect", "riddle"] = Form(...),
    hint: str = Form(default="", max_length=80),
    round_id: str = Form(default="", max_length=64),
    attempt: int = Form(default=1, ge=1, le=3),
    hints_used: int = Form(default=0, ge=0, le=2),
    client_transcript: str = Form(default="", max_length=500),
) -> dict:
    """Transcribe one browser recording through Seeduplex and reply with audio."""
    if mode == "riddle" and not round_id:
        raise HTTPException(status_code=422, detail="riddle round is required")

    settings = get_settings()
    session_id = f"spring_{uuid4().hex[:12]}"
    session_dir = settings.media_dir / "spring" / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "voice.webm").suffix.lower() or ".webm"
    if suffix not in {".webm", ".wav", ".mp3", ".m4a", ".ogg", ".mp4"}:
        raise HTTPException(status_code=415, detail="unsupported audio format")

    source_path = session_dir / f"input{suffix}"
    normalized_path = session_dir / "input_16k.wav"
    reply_path = session_dir / "reply.wav"
    size = 0
    try:
        with source_path.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_SPRING_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="audio exceeds 30 MB",
                    )
                handle.write(chunk)
        if size == 0:
            raise HTTPException(status_code=422, detail="uploaded audio is empty")
        normalize_to_wav(source_path, normalized_path, sample_rate=16_000)
        instructions = _voice_instructions(mode, round_id)
        result = await SeeduplexService().transcribe_and_reply(
            input_wav=normalized_path,
            output_wav=reply_path,
            instructions=instructions,
        )
    except AudioError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SpringActivityError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SeeduplexError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    finally:
        source_path.unlink(missing_ok=True)
        normalized_path.unlink(missing_ok=True)

    user_text = result.input_text or client_transcript.strip()
    payload: dict = {
        "ok": True,
        "source": "seeduplex",
        "user_text": user_text,
        "assistant_text": result.assistant_text,
        "reply_url": f"/media/spring/{session_id}/reply.wav",
        "event_count": result.event_count,
        "logid": result.logid,
        "reply_duration_ms": result.duration_ms,
    }
    if mode == "dialect":
        dialect_result = fallback_dialect(user_text, hint)
        dialect_result["source"] = "seeduplex"
        payload["result"] = dialect_result
    else:
        try:
            payload["judgment"] = judge_riddle(
                round_id,
                user_text,
                attempt=attempt,
                hints_used=hints_used,
            )
        except SpringActivityError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return payload


def _voice_instructions(mode: str, round_id: str) -> str:
    if mode == "dialect":
        return (
            "你是春节方言活动主持人。用户会说一句家乡话。"
            "请根据用词轻松回应，最多两句，可以追问一条线索。"
            "不要声称能识别用户真实身份、籍贯或人口属性。"
        )
    riddle = get_riddle(round_id)
    return (
        "你是春节灯谜主持人。用户会说出答案。"
        f"谜面：{riddle['prompt']}。参考答案：{riddle['answer']}。"
        "请只回应这一题，不要出新的谜语。答对就祝贺，"
        "答错就鼓励并给一个不直接泄底的提示。"
    )

