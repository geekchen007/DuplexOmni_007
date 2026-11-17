"""Keep template metadata and non-navigation dialogue behavior consistent."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from server import database as db
from server.config import get_settings
from server.generator import (
    GenerationError,
    _build_blueprint,
    _normalize_blueprint,
    _schedule_session,
)
from server.schemas import DialogueBlueprint, TaskCreate


CATALOG_PATH = (
    Path(__file__).resolve().parents[1] / "prototypes/assets/scenarios.json"
)


@pytest.fixture()
def catalog_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Use a temporary database without reading credentials or calling models."""
    monkeypatch.setenv("PIPELINE_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_ENV_FILE", str(tmp_path / "missing.env"))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def test_twenty_templates_and_sixty_examples_keep_versions(catalog_runtime: Path) -> None:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    assert len(catalog) == len({item["id"] for item in catalog}) == 20
    assert len({item["category"] for item in catalog}) == 5
    db.init_db()
    for item in catalog:
        assert len(item["examples"]) == 3
        assert item["goal"] and item["user_role"] and item["assistant_role"]
        assert len({example["text"] for example in item["examples"]}) == 3
        for example in item["examples"]:
            TaskCreate(
                title=item["name"],
                template_version=item["id"],
                scenario=example["text"],
            )
        task = db.create_task(
            TaskCreate(
                title=item["name"],
                template_version=item["id"],
                scenario=item["examples"][0]["text"],
            ).model_dump()
        )
        session = db.create_session(
            title=task["title"],
            origin="synthetic",
            language=task["language"],
            scenario=task["scenario"],
            task_id=task["id"],
        )
        assert db.get_task(task["id"])["template_version"] == item["id"]
        assert session["template_version"] == item["id"]


def test_legacy_task_migration_preserves_data(catalog_runtime: Path) -> None:
    with sqlite3.connect(get_settings().database_path) as connection:
        connection.execute(
            "CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT NOT NULL, "
            "mode TEXT NOT NULL, language TEXT NOT NULL, scenario TEXT NOT NULL, "
            "target_events INTEGER NOT NULL, status TEXT NOT NULL, "
            "created_at TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("old", "旧任务", "真人双轨", "zh-CN", "保留原始场景", 3, "published", "2026-01-01"),
        )
    db.init_db()
    db.init_db()
    task = db.get_task("old")
    assert task["scenario"] == "保留原始场景"
    assert task["template_version"] == "custom@1"
    assert len(db.list_tasks()) == 1


def _blueprint(action: str = "continue") -> dict:
    return {
        "title": "博物馆参观介绍",
        "context": "用户在助手介绍时短促附和，助手应继续讲述。",
        "turns": [
            {"actor": "assistant", "text": "博物馆一楼展示城市历史，我们可以从最早的街区模型开始。"},
            {"actor": "user", "text": "嗯，我在听，你接着介绍。", "overlap_ms": 800},
            {"actor": "assistant", "text": "接下来可以看看街道的变化，以及过去使用的交通工具。"},
            {"actor": "user", "text": "好的，我对这些模型很感兴趣。"},
        ],
        "events": [
            {"type": "backchannel", "turn_index": 1, "expected_action": action}
        ],
    }


@pytest.mark.parametrize("action, clipped", [("continue", False), ("yield", True)])
def test_only_yield_cuts_assistant_audio(
    tmp_path: Path, action: str, clipped: bool
) -> None:
    normalized = _normalize_blueprint(_blueprint(action))
    assert [event["type"] for event in normalized["events"]] == ["backchannel"]
    blueprint = DialogueBlueprint.model_validate(normalized)
    rendered = [
        {
            "index": index,
            "actor": turn.actor,
            "text": turn.text,
            "duration_ms": 1500,
            "samples": np.ones(36_000),
            "voice": "test",
        }
        for index, turn in enumerate(blueprint.turns)
    ]
    manifest, events = _schedule_session(
        "sample",
        blueprint,
        rendered,
        tmp_path,
        origin="hybrid",
        template_version="backchannel@1",
    )
    assert manifest["origin"] == "hybrid"
    assert manifest["template_version"] == "backchannel@1"
    assert (manifest["turns"][0]["duration_ms"] < 1500) is clipped
    assert len(events) == 1
    assert events[0]["type"] == "backchannel"
    assert events[0]["details"]["observation_source"] == "synthetic_schedule"


def test_missing_events_are_rejected_instead_of_invented() -> None:
    raw = _blueprint()
    raw["events"] = []
    with pytest.raises(ValueError, match="scenario-grounded"):
        _normalize_blueprint(raw)


def test_bad_generation_fails_without_navigation_fallback() -> None:
    class InvalidModel:
        """Return invalid model output while recording requests."""

        def __init__(self) -> None:
            self.prompts: list[str] = []

        async def chat_json(self, **kwargs: str) -> dict:
            self.prompts.append(kwargs["user"])
            return {"turns": []}

    model = InvalidModel()
    with pytest.raises(GenerationError, match="未替换为其他场景"):
        asyncio.run(_build_blueprint({"scenario": "用户想了解博物馆开放时间。"}, model))
    assert len(model.prompts) == 2
    assert all("用户想了解博物馆开放时间。" in prompt for prompt in model.prompts)
