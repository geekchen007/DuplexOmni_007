"""Fast checks for audio, persistence, revisions and release compilation."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from server import database as db
from server.audio import write_dual_track
from server.config import get_settings
from server.release_service import compile_release


@pytest.fixture()
def isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the application at a temporary runtime for each test."""
    monkeypatch.setenv("PIPELINE_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("DASHSCOPE_ENV_FILE", str(tmp_path / "missing.env"))
    get_settings.cache_clear()
    db.init_db()
    yield tmp_path / "runtime"
    get_settings.cache_clear()


def test_dual_track_writes_aligned_files(tmp_path: Path) -> None:
    samples = np.ones(24_000, dtype=np.float32) * 0.2
    result = write_dual_track(
        tmp_path,
        duration_ms=1500,
        user_segments=[(250, samples)],
        assistant_segments=[(0, samples)],
    )

    assert result["duration_ms"] == 1500
    assert set(result["tracks"]) == {"user", "assistant", "mix"}
    assert all((tmp_path / info["path"]).exists() for info in result["tracks"].values())


def test_event_revision_conflict_preserves_old_version(isolated_runtime: Path) -> None:
    task = db.create_task(
        {
            "title": "测试任务",
            "mode": "脚本合成",
            "language": "zh-CN",
            "scenario": "用户在一次路线播报中要求改去酒店。",
            "target_events": 1,
        }
    )
    session = db.create_session(
        title=task["title"],
        origin="synthetic",
        language="zh-CN",
        scenario=task["scenario"],
        task_id=task["id"],
        status="in_review",
    )
    event = {
        "id": f"{session['id']}_e001",
        "type": "correction",
        "actor": "user",
        "start_ms": 1000,
        "end_ms": 2000,
        "expected_action": "yield",
        "status": "pending",
        "task_version": 2,
        "details": {},
    }
    db.replace_events(session["id"], [event])

    updated = db.update_event(
        session["id"],
        event["id"],
        revision=1,
        reviewer="tester",
        status="approved",
    )
    assert updated is not None
    assert updated["status"] == "approved"

    with pytest.raises(db.RevisionConflict):
        db.update_event(
            session["id"],
            event["id"],
            revision=1,
            reviewer="slow-client",
            status="rework",
        )


def test_release_compiles_approved_session(isolated_runtime: Path) -> None:
    settings = get_settings()
    task = db.create_task(
        {
            "title": "发布测试",
            "mode": "脚本合成",
            "language": "zh-CN",
            "scenario": "用户在一次路线播报中要求改去酒店。",
            "target_events": 1,
        }
    )
    session = db.create_session(
        title=task["title"],
        origin="synthetic",
        language="zh-CN",
        scenario=task["scenario"],
        task_id=task["id"],
        status="in_review",
    )
    session_dir = settings.media_dir / "sessions" / session["id"]
    samples = np.ones(24_000, dtype=np.float32) * 0.1
    track_data = write_dual_track(
        session_dir,
        duration_ms=1000,
        user_segments=[(0, samples)],
        assistant_segments=[(0, samples)],
    )
    for info in track_data["tracks"].values():
        info["url"] = f"/media/sessions/{session['id']}/{info['path']}"

    event = {
        "id": f"{session['id']}_e001",
        "type": "correction",
        "actor": "user",
        "start_ms": 100,
        "end_ms": 500,
        "expected_action": "yield",
        "status": "pending",
        "task_version": 2,
        "details": {},
    }
    db.replace_events(session["id"], [event])
    db.update_session(
        session["id"],
        tracks_json=json.dumps(track_data, ensure_ascii=False),
        manifest_json=json.dumps(
            {
                "session_id": session["id"],
                "manifest_hash": "test-hash",
                "origin": "synthetic",
            },
            ensure_ascii=False,
        ),
    )
    db.update_event(
        session["id"],
        event["id"],
        revision=1,
        reviewer="tester",
        status="approved",
    )

    release = compile_release(name="test-release", language="zh-CN")
    assert release["sample_count"] == 1
    assert release["event_count"] == 1
    second = compile_release(name="test-release", language="zh-CN")
    assert second["manifest_hash"] == release["manifest_hash"]
    archive = Path(release["release"]["archive"])
    assert archive.exists()
    assert archive.stat().st_size > 0
