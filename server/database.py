"""SQLite persistence for tasks, sessions, event revisions and releases."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from server.config import get_settings


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    mode TEXT NOT NULL,
    template_version TEXT NOT NULL DEFAULT 'custom@1',
    behavior_profile TEXT NOT NULL DEFAULT 'rich',
    language TEXT NOT NULL,
    scenario TEXT NOT NULL,
    target_events INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    title TEXT NOT NULL,
    origin TEXT NOT NULL,
    status TEXT NOT NULL,
    language TEXT NOT NULL,
    template_version TEXT NOT NULL,
    scenario TEXT NOT NULL,
    transcript_json TEXT NOT NULL DEFAULT '[]',
    events_json TEXT NOT NULL DEFAULT '[]',
    tracks_json TEXT NOT NULL DEFAULT '{}',
    model_meta_json TEXT NOT NULL DEFAULT '{}',
    manifest_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(task_id) REFERENCES tasks(id)
);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    type TEXT NOT NULL,
    actor TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    expected_action TEXT NOT NULL,
    actual_action TEXT,
    status TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    review_note TEXT,
    reviewer TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS event_revisions (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    previous_json TEXT NOT NULL,
    new_json TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(event_id) REFERENCES events(id)
);

CREATE TABLE IF NOT EXISTS releases (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    language TEXT NOT NULL,
    status TEXT NOT NULL,
    manifest_hash TEXT NOT NULL,
    sample_count INTEGER NOT NULL,
    event_count INTEGER NOT NULL,
    release_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_task_id ON sessions(task_id);
CREATE INDEX IF NOT EXISTS idx_events_session_id ON events(session_id);
CREATE INDEX IF NOT EXISTS idx_events_status ON events(status);
CREATE INDEX IF NOT EXISTS idx_releases_created_at ON releases(created_at);
"""


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    """Create a readable stable-prefix identifier."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@contextmanager
def connect(database_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a configured SQLite connection with row dictionaries."""
    path = database_path or get_settings().database_path
    connection = sqlite3.connect(path, timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _json_load(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def init_db() -> None:
    """Create all tables and a default operator task when the DB is empty."""
    settings = get_settings()
    with connect(settings.database_path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA)
        task_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(tasks)")
        }
        if "template_version" not in task_columns:
            connection.execute(
                "ALTER TABLE tasks ADD COLUMN template_version "
                "TEXT NOT NULL DEFAULT 'custom@1'"
            )
        if "behavior_profile" not in task_columns:
            connection.execute(
                "ALTER TABLE tasks ADD COLUMN behavior_profile "
                "TEXT NOT NULL DEFAULT 'rich'"
            )
        existing = connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        if existing == 0:
            _insert_task(
                connection,
                {
                    "title": "路线播报中改口",
                    "template_version": "route-correction@3",
                    "mode": "脚本合成",
                    "language": "zh-CN",
                    "scenario": (
                        "助手正在播报机场路线。用户在中途说“等等，改去酒店”。"
                        "助手停止旧播报，等待用户说完，再更新任务并播报酒店路线。"
                    ),
                    "target_events": 3,
                },
            )


def _insert_task(connection: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    task = {
        "id": new_id("task"),
        "title": payload["title"],
        "mode": payload["mode"],
        "template_version": payload.get("template_version", "custom@1"),
        "behavior_profile": payload.get("behavior_profile", "rich"),
        "language": payload["language"],
        "scenario": payload["scenario"],
        "target_events": int(payload["target_events"]),
        "status": "published",
        "created_at": utc_now(),
    }
    connection.execute(
        """
        INSERT INTO tasks
            (id, title, mode, template_version, behavior_profile, language, scenario,
             target_events, status, created_at)
        VALUES
            (:id, :title, :mode, :template_version, :behavior_profile, :language, :scenario,
             :target_events, :status, :created_at)
        """,
        task,
    )
    return task


def create_task(payload: dict[str, Any]) -> dict[str, Any]:
    with connect() as connection:
        return _insert_task(connection, payload)


def list_tasks(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM tasks ORDER BY datetime(created_at) DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_task(task_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def create_session(
    *,
    title: str,
    origin: str,
    language: str,
    scenario: str,
    task_id: str | None,
    status: str = "generating",
) -> dict[str, Any]:
    timestamp = utc_now()
    task = get_task(task_id) if task_id else None
    session = {
        "id": new_id("session"),
        "task_id": task_id,
        "title": title,
        "origin": origin,
        "status": status,
        "language": language,
        "template_version": task["template_version"] if task else "custom@1",
        "scenario": scenario,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO sessions
                (id, task_id, title, origin, status, language, template_version,
                 scenario, created_at, updated_at)
            VALUES
                (:id, :task_id, :title, :origin, :status, :language,
                 :template_version, :scenario, :created_at, :updated_at)
            """,
            session,
        )
    return get_session(session["id"]) or session


def update_session(session_id: str, **fields: Any) -> None:
    allowed = {
        "title",
        "status",
        "transcript_json",
        "events_json",
        "tracks_json",
        "model_meta_json",
        "manifest_json",
        "error",
    }
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return
    if any(key.endswith("_json") and not isinstance(value, str) for key, value in updates.items()):
        raise TypeError("JSON fields must be serialized before storing")
    updates["updated_at"] = utc_now()
    assignments = ", ".join(f"{key} = ?" for key in updates)
    values = [*updates.values(), session_id]
    with connect() as connection:
        connection.execute(f"UPDATE sessions SET {assignments} WHERE id = ?", values)


def replace_events(session_id: str, events: list[dict[str, Any]]) -> None:
    """Replace the generated event set while preserving prior revisions."""
    now = utc_now()
    with connect() as connection:
        old_rows = connection.execute(
            "SELECT * FROM events WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        for row in old_rows:
            connection.execute(
                """
                INSERT INTO event_revisions
                    (id, event_id, previous_json, new_json, reviewer, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("rev"),
                    row["id"],
                    _json_dump(dict(row)),
                    _json_dump({"replaced": True}),
                    "system",
                    now,
                ),
            )
        connection.execute(
            "UPDATE events SET status = 'superseded', updated_at = ? WHERE session_id = ?",
            (now, session_id),
        )
        for event in events:
            connection.execute(
                """
                INSERT INTO events
                    (id, session_id, type, actor, start_ms, end_ms,
                     expected_action, actual_action, status, task_version,
                     details_json, review_note, reviewer, revision,
                     created_at, updated_at)
                VALUES
                    (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["id"],
                    session_id,
                    event["type"],
                    event["actor"],
                    int(event["start_ms"]),
                    int(event["end_ms"]),
                    event["expected_action"],
                    event.get("actual_action"),
                    event.get("status", "pending"),
                    int(event.get("task_version", 1)),
                    _json_dump(event.get("details", {})),
                    event.get("review_note"),
                    event.get("reviewer"),
                    1,
                    now,
                    now,
                ),
            )


def _event_dict(row: sqlite3.Row) -> dict[str, Any]:
    event = dict(row)
    event["details"] = _json_load(event.pop("details_json"), {})
    return event


def get_session(session_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        event_rows = connection.execute(
            """
            SELECT * FROM events
            WHERE session_id = ? AND status != 'superseded'
            ORDER BY start_ms, id
            """,
            (session_id,),
        ).fetchall()
        task_row = (
            connection.execute(
                "SELECT * FROM tasks WHERE id = ?",
                (row["task_id"],),
            ).fetchone()
            if row["task_id"]
            else None
        )
    session = dict(row)
    for field in ("transcript_json", "events_json", "tracks_json", "model_meta_json", "manifest_json"):
        key = field.removesuffix("_json")
        session[key] = _json_load(session.pop(field), [] if field in {"transcript_json", "events_json"} else {})
    session["events"] = [_event_dict(event) for event in event_rows]
    session["task"] = dict(task_row) if task_row else None
    return session


def list_sessions(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT s.*,
                   COUNT(e.id) AS event_count,
                   SUM(CASE WHEN e.status = 'approved' THEN 1 ELSE 0 END) AS approved_events
            FROM sessions s
            LEFT JOIN events e ON e.session_id = s.id
                AND e.status != 'superseded'
            GROUP BY s.id
            ORDER BY datetime(s.created_at) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    sessions = []
    for row in rows:
        item = dict(row)
        item["tracks"] = _json_load(item.pop("tracks_json"), {})
        item["model_meta"] = _json_load(item.pop("model_meta_json"), {})
        item.pop("transcript_json", None)
        item.pop("events_json", None)
        item.pop("manifest_json", None)
        sessions.append(item)
    return sessions


def latest_session() -> dict[str, Any] | None:
    sessions = list_sessions(limit=1)
    return get_session(sessions[0]["id"]) if sessions else None


def update_event(
    session_id: str,
    event_id: str,
    *,
    revision: int,
    reviewer: str,
    expected_action: str | None = None,
    status: str | None = None,
    review_note: str | None = None,
) -> dict[str, Any] | None:
    """Apply an optimistic update and preserve the old event JSON."""
    now = utc_now()
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM events WHERE id = ? AND session_id = ?",
            (event_id, session_id),
        ).fetchone()
        if not row:
            return None
        current = _event_dict(row)
        if int(row["revision"]) != revision:
            raise RevisionConflict(current)

        updated = current.copy()
        if expected_action is not None:
            updated["expected_action"] = expected_action
        if status is not None:
            updated["status"] = status
        if review_note is not None:
            updated["review_note"] = review_note
        updated["reviewer"] = reviewer
        updated["revision"] = revision + 1
        updated["updated_at"] = now
        connection.execute(
            """
            UPDATE events
            SET expected_action = ?, status = ?, review_note = ?,
                reviewer = ?, revision = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                updated["expected_action"],
                updated["status"],
                updated.get("review_note"),
                reviewer,
                revision + 1,
                now,
                event_id,
            ),
        )
        connection.execute(
            """
            INSERT INTO event_revisions
                (id, event_id, previous_json, new_json, reviewer, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                new_id("rev"),
                event_id,
                _json_dump(current),
                _json_dump(updated),
                reviewer,
                now,
            ),
        )
        statuses = [
            item[0]
            for item in connection.execute(
                "SELECT status FROM events WHERE session_id = ? AND status != 'superseded'",
                (session_id,),
            ).fetchall()
        ]
        if statuses and all(item == "approved" for item in statuses):
            session_status = "approved"
        elif any(item == "rework" for item in statuses):
            session_status = "rework"
        else:
            session_status = "in_review"
        connection.execute(
            "UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
            (session_status, now, session_id),
        )
    return get_session(session_id)


class RevisionConflict(RuntimeError):
    """Raised when a client submits an old event revision."""

    def __init__(self, current: dict[str, Any]):
        super().__init__("event revision conflict")
        self.current = current


def _release_dict(row: sqlite3.Row) -> dict[str, Any]:
    release = dict(row)
    release["release"] = _json_load(release.pop("release_json"), {})
    return release


def create_release_record(
    *,
    release_id: str,
    name: str,
    language: str,
    manifest_hash: str,
    sample_count: int,
    event_count: int,
    release_data: dict[str, Any],
) -> dict[str, Any]:
    now = utc_now()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO releases
                (id, name, language, status, manifest_hash, sample_count,
                 event_count, release_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                release_id,
                name,
                language,
                "published",
                manifest_hash,
                sample_count,
                event_count,
                _json_dump(release_data),
                now,
            ),
        )
    return get_release(release_id) or {"id": release_id, **release_data}


def get_release(release_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM releases WHERE id = ?",
            (release_id,),
        ).fetchone()
    return _release_dict(row) if row else None


def list_releases(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM releases ORDER BY datetime(created_at) DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_release_dict(row) for row in rows]


def approved_sessions(language: str) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id FROM sessions
            WHERE status = 'approved' AND language = ?
            ORDER BY datetime(created_at)
            """,
            (language,),
        ).fetchall()
    return [session for row in rows if (session := get_session(row["id"]))]


def dashboard() -> dict[str, Any]:
    with connect() as connection:
        counts = connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM tasks) AS tasks,
                (SELECT COUNT(*) FROM sessions) AS sessions,
                (SELECT COUNT(*) FROM events) AS events,
                (SELECT COUNT(*) FROM events WHERE status = 'pending') AS pending_events,
                (SELECT COUNT(*) FROM events WHERE status = 'approved') AS approved_events,
                (SELECT COUNT(*) FROM releases) AS releases
            """
        ).fetchone()
        duration_rows = connection.execute(
            "SELECT tracks_json FROM sessions WHERE status != 'failed'"
        ).fetchall()

    total_ms = 0
    for row in duration_rows:
        tracks = _json_load(row["tracks_json"], {})
        total_ms += int(tracks.get("duration_ms", 0))

    event_count = counts["events"] or 0
    approved = counts["approved_events"] or 0
    machine_pass = round((approved / event_count) * 100, 1) if event_count else 100.0
    return {
        "tasks": counts["tasks"],
        "sessions": counts["sessions"],
        "events": event_count,
        "pending_events": counts["pending_events"],
        "approved_events": approved,
        "releases": counts["releases"],
        "audio_hours": round(total_ms / 3_600_000, 2),
        "machine_pass": machine_pass,
        "recent_tasks": list_tasks(limit=8),
        "recent_sessions": list_sessions(limit=8),
        "latest_release": list_releases(limit=1)[0] if counts["releases"] else None,
    }
