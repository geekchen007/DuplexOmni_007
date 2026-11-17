"""FastAPI application for the full-duplex data pipeline."""

from __future__ import annotations

import json
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from server import database as db
from server.audio import (
    AudioError,
    mix_uploaded_tracks,
    normalize_to_wav,
    sha256_json,
)
from server.config import get_settings
from server.dashscope_service import DashScopeService, ModelServiceError
from server.generator import GenerationError, generate_session
from server.hybrid_api import router as hybrid_router
from server.duplex_stream import router as duplex_router
from server.release_service import ReleaseError, archive_path, compile_release
from server.schemas import (
    EventPatch,
    ReleaseCreateRequest,
    SessionCreateRequest,
    SessionGenerateRequest,
    TaskCreate,
)
from server.spring_api import router as spring_router


MAX_UPLOAD_BYTES = 80 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="Signal Desk API",
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
app.include_router(spring_router)
app.include_router(hybrid_router)
app.include_router(duplex_router)


def _model() -> DashScopeService:
    return DashScopeService()


@app.get("/api/health")
async def health() -> dict[str, Any]:
    status = _model().status()
    return {
        "ok": status["configured"],
        "service": "signal-desk",
        "models": status,
    }


@app.get("/api/dashboard")
async def dashboard() -> dict[str, Any]:
    return db.dashboard()


@app.get("/api/tasks")
async def tasks() -> list[dict[str, Any]]:
    return db.list_tasks()


@app.post("/api/tasks", status_code=201)
async def create_task(payload: TaskCreate) -> dict[str, Any]:
    return db.create_task(payload.model_dump())


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str) -> dict[str, Any]:
    task = db.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="task not found")
    return task


@app.get("/api/sessions")
async def sessions() -> list[dict[str, Any]]:
    return db.list_sessions()


@app.get("/api/sessions/latest")
async def latest_session() -> dict[str, Any]:
    session = db.latest_session()
    if not session:
        raise HTTPException(status_code=404, detail="no sessions yet")
    return session


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, Any]:
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    return session


@app.post("/api/sessions", status_code=201)
async def create_session(payload: SessionCreateRequest) -> dict[str, Any]:
    task = db.get_task(payload.task_id) if payload.task_id else None
    session = db.create_session(
        title=payload.title,
        origin=payload.origin,
        language=payload.language,
        scenario=task["scenario"] if task else "真人双轨上传",
        task_id=payload.task_id,
        status="draft",
    )
    return session


@app.post("/api/sessions/generate")
async def generate(request: SessionGenerateRequest) -> dict[str, Any]:
    try:
        return await generate_session(request.task_id, _model())
    except GenerationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/sessions/{session_id}/tracks/{actor}")
async def upload_track(
    session_id: str,
    actor: Literal["user", "assistant"],
    file: UploadFile = File(...),
) -> dict[str, Any]:
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    if session["origin"] not in {"human", "hybrid"}:
        raise HTTPException(status_code=409, detail="session does not accept source tracks")
    if session.get("model_meta", {}).get("capture_mode") in {"human_ai_manual_capture", "human_ai_streaming"}:
        raise HTTPException(status_code=409, detail="真人 × AI 会话请通过交互采集页提交，不能替换整轨")

    settings = get_settings()
    session_dir = settings.media_dir / "sessions" / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "track.webm").suffix.lower() or ".webm"
    if suffix not in {".webm", ".wav", ".mp3", ".m4a", ".ogg", ".mp4"}:
        raise HTTPException(status_code=415, detail="unsupported audio format")
    source_path = session_dir / f"raw_{actor}{suffix}"
    size = 0
    with source_path.open("wb") as handle:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                handle.close()
                source_path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="audio exceeds 80 MB")
            handle.write(chunk)
    if size == 0:
        source_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="uploaded audio is empty")

    try:
        normalized_path = normalize_to_wav(source_path, session_dir / f"{actor}.wav")
    except AudioError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    user_path = session_dir / "user.wav"
    assistant_path = session_dir / "assistant.wav"
    try:
        track_data = mix_uploaded_tracks(
            session_dir,
            user_path if user_path.exists() else None,
            assistant_path if assistant_path.exists() else None,
        )
    except AudioError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    for role, info in track_data["tracks"].items():
        info["url"] = f"/media/sessions/{session_id}/{info['path']}"
        info["role"] = role

    transcript = session.get("transcript", [])
    transcript = [item for item in transcript if item.get("actor") != actor]
    asr_warning = None
    try:
        text = await _model().transcribe(normalized_path)
        if text:
            transcript.append(
                {
                    "actor": actor,
                    "text": text,
                    "start_ms": 0,
                    "end_ms": track_data["duration_ms"],
                    "source": "dashscope_asr",
                }
            )
    except Exception as exc:
        asr_warning = str(exc)[:300]

    transcript.sort(key=lambda item: (item.get("start_ms", 0), item.get("actor", "")))
    event = {
        "id": db.new_id("event"),
        "type": "human_utterance",
        "actor": actor,
        "start_ms": 0,
        "end_ms": track_data["duration_ms"],
        "expected_action": "hold",
        "actual_action": "pending",
        "status": "pending",
        "task_version": 1,
        "details": {
            "observation_source": "human_recording",
            "asr_warning": asr_warning,
        },
    }
    manifest = {
        "schema_version": "1.0",
        "session_id": session_id,
        "origin": session["origin"],
        "duration_ms": track_data["duration_ms"],
        "sample_rate": track_data["sample_rate"],
        "tracks": {
            role: {"path": info["path"], "sha256": info["sha256"]}
            for role, info in track_data["tracks"].items()
        },
        "turns": transcript,
        "events": [event],
    }
    manifest["manifest_hash"] = sha256_json(manifest)

    db.update_session(
        session_id,
        status="in_review",
        transcript_json=json.dumps(transcript, ensure_ascii=False),
        events_json=json.dumps([event], ensure_ascii=False),
        tracks_json=json.dumps(track_data, ensure_ascii=False),
        model_meta_json=json.dumps(
            {
                "asr_model": settings.asr_model,
                "asr_warning": asr_warning,
            },
            ensure_ascii=False,
        ),
        manifest_json=json.dumps(manifest, ensure_ascii=False),
        error=None,
    )
    db.replace_events(session_id, [event])
    return db.get_session(session_id) or session


@app.patch("/api/sessions/{session_id}/events/{event_id}")
async def patch_event(
    session_id: str,
    event_id: str,
    payload: EventPatch,
) -> dict[str, Any]:
    try:
        session = db.update_event(
            session_id,
            event_id,
            revision=payload.revision,
            reviewer=payload.reviewer,
            expected_action=payload.expected_action,
            status=payload.status,
            review_note=payload.review_note,
        )
    except db.RevisionConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "event revision conflict",
                "current": exc.current,
            },
        ) from exc
    if not session:
        raise HTTPException(status_code=404, detail="event not found")
    return session


@app.post("/api/sessions/{session_id}/approve")
async def approve_session(session_id: str) -> dict[str, Any]:
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    if not session["events"]:
        raise HTTPException(status_code=409, detail="session has no events")
    updated = session
    for event in session["events"]:
        updated = db.update_event(
            session_id,
            event["id"],
            revision=event["revision"],
            reviewer="bulk-review",
            status="approved",
        ) or updated
    return updated


@app.get("/api/releases")
async def releases() -> list[dict[str, Any]]:
    return db.list_releases()


@app.get("/api/releases/latest")
async def latest_release() -> dict[str, Any]:
    releases_list = db.list_releases(limit=1)
    if not releases_list:
        raise HTTPException(status_code=404, detail="no releases yet")
    return releases_list[0]


@app.post("/api/releases", status_code=201)
async def create_release(payload: ReleaseCreateRequest) -> dict[str, Any]:
    try:
        return compile_release(name=payload.name, language=payload.language)
    except ReleaseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/releases/{release_id}/download")
async def download_release(release_id: str) -> FileResponse:
    try:
        path = archive_path(release_id)
    except ReleaseError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path, media_type="application/zip", filename=path.name)


@app.get("/api/system/ffmpeg")
async def ffmpeg_status() -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        first_line = result.stdout.splitlines()[0]
        return {"available": True, "version": first_line}
    except (OSError, subprocess.SubprocessError):
        return {"available": False}


app.mount("/media", StaticFiles(directory=get_settings().media_dir), name="media")
app.mount("/", StaticFiles(directory=get_settings().prototypes_dir, html=True), name="frontend")
