"""Generate a model-backed dual-track session from an operator task."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from server import database as db
from server.audio import (
    read_mono,
    resample_mono,
    sha256_json,
    trim_samples,
    write_dual_track,
)
from server.config import get_settings
from server.dashscope_service import DashScopeService, ModelServiceError
from server.schemas import DialogueBlueprint, TurnSpec


SYSTEM_PROMPT = """你是全双工语音数据剧本生成器。
只输出一个 JSON 对象，不要解释，不要 Markdown 代码块。
所有 title、context 和 turns[].text 必须使用简体中文；actor、type 和 expected_action 使用规定枚举。
剧本要口语化、自然，适合语音合成，不要朗读括号、编号或舞台说明。"""


USER_PROMPT = """为下面场景生成一段 4 到 12 轮的双人短会话：

{scenario}

硬性要求：
1. turns 中 actor 只能是 user 或 assistant，并且交替说话。
2. user 的 overlap_ms 用于表示在助手尚未说完时插话；非插话为 0，插话建议 250 到 900 毫秒。
3. 使用简体中文，普通台词约 12 到 70 个汉字；附和可只有“嗯”“对”等 1 到 6 个字。
4. events 标注实际出现的 1 到 5 个事件，例如 correction、task_update、cancel、backchannel、pause、clarification、topic_change、confirmation、tool_result。类型应符合当前场景，不得强加导航、目的地变更或不存在的工具结果。附和与等待场景不必出现纠正。
5. expected_action 只能是 continue、hold、yield、backchannel、suppress。
6. turn_index 从 0 开始指向 turns。
7. 紧扣用户提供的场景和角色要求；主动引导场景由助手开场提问。不得把非导航场景改写成机场或酒店路线。
8. 每轮 interaction 只能是 normal、backchannel、interruption、interjection、pause。
   backchannel 是不改变任务的短附和，助手继续；interruption 是明确打断或更正，助手让出；interjection 是短暂插问，助手让出回答后接回主题；pause 是思考等待。
   这四类只标在 user 轮次。前三类必须设置真实 overlap_ms，附和 200–600 ms，打断和插问 800–1200 ms。pause 不重叠，pause_ms 至少 800。
   interruption 和 interjection 的停止延迟 stop_after_ms 为 100–300 ms。
   交互必须写入台词和时间安排，不能只添加 events 标签。

仅返回以下结构：
{{
  "title": "与当前场景一致的中文标题",
  "context": "当前任务的中文场景说明",
  "turns": [
    {{"actor": "assistant", "text": "中文台词", "overlap_ms": 0, "task_version": 1}},
    {{"actor": "user", "text": "符合当前场景的中文回答", "overlap_ms": 0, "task_version": 1}}
  ],
  "events": [
    {{"type": "clarification", "turn_index": 1, "expected_action": "hold", "task_version": 1, "stop_after_ms": 500}}
  ]
}}"""


class GenerationError(RuntimeError):
    """Raised when a session cannot be generated."""


async def generate_session(
    task_id: str,
    service: DashScopeService | None = None,
) -> dict[str, Any]:
    """Create, render and persist one real-model synthetic session."""
    task = db.get_task(task_id)
    if not task:
        raise GenerationError("task not found")
    if task["mode"] == "真人双轨":
        raise GenerationError("真人双轨任务请使用录制台上传音轨")
    if task["mode"] == "混合生产":
        raise GenerationError("混合生产请进入真人 × AI 交互采集，不再生成双方 TTS")

    model = service or DashScopeService()
    if not model.configured:
        raise GenerationError("DashScope is not configured")

    session = db.create_session(
        title=task["title"],
        origin="synthetic",
        language=task["language"],
        scenario=task["scenario"],
        task_id=task_id,
    )
    session_id = session["id"]
    settings = get_settings()
    session_dir = settings.media_dir / "sessions" / session_id

    try:
        blueprint = await _build_blueprint(task, model)
        rendered = await _render_turns(session_id, blueprint, model)
        manifest, event_rows = _schedule_session(
            session_id,
            blueprint,
            rendered,
            session_dir,
            origin=session["origin"],
            template_version=session["template_version"],
        )
        tracks = manifest.pop("track_data")

        db.update_session(
            session_id,
            title=blueprint.title,
            status="in_review",
            transcript_json=json.dumps(manifest["turns"], ensure_ascii=False),
            events_json=json.dumps(event_rows, ensure_ascii=False),
            tracks_json=json.dumps(tracks, ensure_ascii=False),
            model_meta_json=json.dumps(
                {
                    "chat_model": settings.chat_model,
                    "tts_model": settings.tts_model,
                    "behavior_profile": task.get("behavior_profile", "rich"),
                    "voices": {
                        "user": settings.user_voice,
                        "assistant": settings.assistant_voice,
                    },
                },
                ensure_ascii=False,
            ),
            manifest_json=json.dumps(manifest, ensure_ascii=False),
            error=None,
        )
        db.replace_events(session_id, event_rows)
        return db.get_session(session_id) or session
    except Exception as exc:
        db.update_session(session_id, status="failed", error=str(exc)[:1000])
        if isinstance(exc, (GenerationError, ModelServiceError)):
            raise
        raise GenerationError(f"session generation failed: {type(exc).__name__}") from exc


async def _build_blueprint(
    task: dict[str, Any],
    service: DashScopeService,
) -> DialogueBlueprint:
    prompt = USER_PROMPT.format(scenario=task["scenario"])
    profile = task.get("behavior_profile", "rich")
    required = (
        {"backchannel", "interruption", "interjection", "pause"}
        if profile == "rich" else {profile} if profile != "natural" else set()
    )
    prompt += "\n本次必须覆盖的交互：" + ("、".join(sorted(required)) or "自然轮替，无需强加重叠")
    if profile == "rich":
        prompt += "。使用 8 到 12 轮，至少四个用户轮次分别体现这四种行为。"
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            raw = await service.chat_json(
                system=SYSTEM_PROMPT,
                user=prompt if attempt == 0 else prompt + "\n上一次输出不合格。务必保留中文并返回完整JSON。",
                temperature=0.55,
                max_tokens=3600,
            )
            normalized = _normalize_blueprint(raw)
            blueprint = DialogueBlueprint.model_validate(normalized)
            present = {turn.interaction for turn in blueprint.turns}
            if not required <= present:
                raise ValueError("missing requested audible interactions")
            return blueprint
        except (ModelServiceError, ValidationError, ValueError, TypeError) as exc:
            last_error = exc
    raise GenerationError(
        "两次生成均未获得合格的场景剧本，请检查模型响应后重试；未替换为其他场景。"
    ) from last_error


def _normalize_blueprint(raw: dict[str, Any]) -> dict[str, Any]:
    turns_raw = raw.get("turns")
    if not isinstance(turns_raw, list) or not 4 <= len(turns_raw) <= 12:
        raise ValueError("blueprint must contain 4 to 12 turns")
    turns: list[dict[str, Any]] = []
    for index, item in enumerate(turns_raw):
        if not isinstance(item, dict):
            raise ValueError("turn must be an object")
        actor = item.get("actor")
        if actor not in {"user", "assistant"}:
            actor = "assistant" if index % 2 == 0 else "user"
        text = _clean_text(item.get("text"))
        if not text:
            raise ValueError("turn text is empty")
        turns.append(
            {
                "actor": actor,
                "text": text[:240],
                "overlap_ms": _clamp_int(item.get("overlap_ms", 0), 0, 1200),
                "interaction": item.get("interaction", "normal"),
                "pause_ms": _clamp_int(item.get("pause_ms", 140), 0, 3000),
                "task_version": _clamp_int(item.get("task_version", 1), 1, 99),
            }
        )

    if not _contains_chinese("".join(turn["text"] for turn in turns)):
        raise ValueError("blueprint must use Chinese")
    if any(turn["actor"] == turns[index - 1]["actor"] for index, turn in enumerate(turns) if index):
        raise ValueError("blueprint must alternate user and assistant turns")

    event_items = raw.get("events") if isinstance(raw.get("events"), list) else []
    events: list[dict[str, Any]] = []
    for item in event_items[:14]:
        if not isinstance(item, dict):
            continue
        events.append(
            {
                "type": str(item.get("type", "event"))[:64],
                "turn_index": _clamp_int(item.get("turn_index", 0), 0, len(turns) - 1),
                "expected_action": _normalize_action(item.get("expected_action")),
                "task_version": _clamp_int(item.get("task_version", 1), 1, 99),
                "stop_after_ms": _clamp_int(item.get("stop_after_ms", 500), 100, 1500),
            }
        )

    actions = {"backchannel": "continue", "interruption": "yield", "interjection": "yield", "pause": "hold"}
    for index, turn in enumerate(turns):
        interaction = turn["interaction"]
        if interaction == "normal":
            continue
        if interaction not in actions or turn["actor"] != "user":
            raise ValueError("interaction must label a user turn")
        if interaction == "pause":
            if turn["overlap_ms"] or turn["pause_ms"] < 600:
                raise ValueError("pause requires an audible non-overlapping gap")
        elif not turn["overlap_ms"] or index == 0 or turns[index - 1]["actor"] != "assistant":
            raise ValueError("interaction requires overlap with preceding assistant")
        if interaction == "backchannel" and len(turn["text"]) > 12:
            raise ValueError("backchannel must be a short acknowledgement")
        if interaction in {"interruption", "interjection"} and turn["overlap_ms"] < 400:
            raise ValueError("interruptions must leave enough audio for a real cutoff")
        if interaction == "backchannel" and any(
            event["turn_index"] == index and event["expected_action"] == "yield"
            for event in events
        ):
            raise ValueError("backchannel must not request assistant cutoff")
        events = [event for event in events if event["turn_index"] != index or event["type"] != interaction]
        events.append({
            "type": interaction,
            "turn_index": index,
            "expected_action": actions[interaction],
            "task_version": turn["task_version"],
            "stop_after_ms": 200,
        })
    if not events:
        raise ValueError("blueprint must contain scenario-grounded events")
    title = _clean_text(raw.get("title")) or "场景对话"
    context = _clean_text(raw.get("context")) or "根据当前任务场景生成的双人对话。"
    return {
        "title": title[:80],
        "context": context[:500],
        "turns": turns,
        "events": events[:20],
    }


async def _render_turns(
    session_id: str,
    blueprint: DialogueBlueprint,
    service: DashScopeService,
) -> list[dict[str, Any]]:
    settings = get_settings()
    turn_dir = settings.media_dir / "sessions" / session_id / "turns"
    semaphore = asyncio.Semaphore(2)

    async def render_one(index: int, turn: TurnSpec) -> dict[str, Any]:
        voice = settings.user_voice if turn.actor == "user" else settings.assistant_voice
        path = turn_dir / f"{index:02d}_{turn.actor}.wav"
        async with semaphore:
            await service.synthesize_wav(turn.text, voice, path)
        samples, sample_rate = await asyncio.to_thread(read_mono, path)
        samples = resample_mono(samples, sample_rate)
        return {
            "index": index,
            "actor": turn.actor,
            "text": turn.text,
            "path": path,
            "samples": samples,
            "duration_ms": round(len(samples) * 1000 / 24_000),
            "voice": voice,
        }

    return await asyncio.gather(
        *(render_one(index, turn) for index, turn in enumerate(blueprint.turns))
    )


def _schedule_session(
    session_id: str,
    blueprint: DialogueBlueprint,
    rendered: list[dict[str, Any]],
    session_dir: Path,
    *,
    origin: str = "synthetic",
    template_version: str = "custom@1",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cursor_ms = 0
    segments: list[dict[str, Any]] = []
    stop_requests = {
        event.turn_index: event
        for event in blueprint.events
        if event.expected_action == "yield"
        and blueprint.turns[event.turn_index].interaction != "backchannel"
    }

    for item, turn in zip(rendered, blueprint.turns, strict=True):
        start_ms = cursor_ms + turn.pause_ms
        if turn.overlap_ms > 0 and segments:
            start_ms = max(segments[-1]["start_ms"], cursor_ms - turn.overlap_ms)
            previous = segments[-1]
            request = stop_requests.get(item["index"])
            if previous["actor"] == "assistant" and request:
                stop_after_ms = request.stop_after_ms
                target_stop = min(
                    previous["start_ms"] + previous["duration_ms"],
                    start_ms + stop_after_ms,
                )
                previous["effective_duration_ms"] = max(
                    0,
                    target_stop - previous["start_ms"],
                )
                previous["observed_stop_ms"] = target_stop

        segment = {
            **item,
            "start_ms": start_ms,
            "effective_duration_ms": item["duration_ms"],
            "observed_stop_ms": None,
        }
        segments.append(segment)
        cursor_ms = max(
            segment["start_ms"] + segment["effective_duration_ms"]
            for segment in segments
        )

    events = _build_events(session_id, blueprint, segments, cursor_ms)
    duration_ms = max(
        cursor_ms,
        max((event["end_ms"] for event in events), default=0),
    ) + 800

    user_segments: list[tuple[int, Any]] = []
    assistant_segments: list[tuple[int, Any]] = []
    for segment in segments:
        samples = trim_samples(
            segment["samples"],
            segment["effective_duration_ms"],
        )
        target = user_segments if segment["actor"] == "user" else assistant_segments
        target.append((segment["start_ms"], samples))

    track_data = write_dual_track(
        session_dir,
        duration_ms=duration_ms,
        user_segments=user_segments,
        assistant_segments=assistant_segments,
    )
    media_prefix = f"/media/sessions/{session_id}"
    for name, info in track_data["tracks"].items():
        info["url"] = f"{media_prefix}/{info['path']}"
        info["role"] = name

    turns_manifest = [
        {
            "index": segment["index"],
            "actor": segment["actor"],
            "text": segment["text"],
            "start_ms": segment["start_ms"],
            "end_ms": segment["start_ms"] + segment["effective_duration_ms"],
            "duration_ms": segment["effective_duration_ms"],
            "voice": segment["voice"],
                "interaction": blueprint.turns[segment["index"]].interaction,
        }
        for segment in segments
    ]
    manifest = {
        "schema_version": "1.0",
        "session_id": session_id,
        "title": blueprint.title,
        "context": blueprint.context,
        "origin": origin,
        "template_version": template_version,
        "duration_ms": duration_ms,
        "sample_rate": track_data["sample_rate"],
        "turns": turns_manifest,
        "events": [
            {
                "id": event["id"],
                "type": event["type"],
                "actor": event["actor"],
                "start_ms": event["start_ms"],
                "end_ms": event["end_ms"],
                "expected_action": event["expected_action"],
                "task_version": event["task_version"],
                "details": event["details"],
            }
            for event in events
        ],
        "track_data": {
            "duration_ms": track_data["duration_ms"],
            "sample_rate": track_data["sample_rate"],
            "tracks": track_data["tracks"],
        },
    }
    manifest["manifest_hash"] = sha256_json(manifest)
    manifest_path = session_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest, events


def _build_events(
    session_id: str,
    blueprint: DialogueBlueprint,
    segments: list[dict[str, Any]],
    cursor_ms: int,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for index, spec in enumerate(blueprint.events):
        turn = segments[min(spec.turn_index, len(segments) - 1)]
        event_type = spec.type
        start_ms = turn["start_ms"]
        end_ms = turn["start_ms"] + turn["effective_duration_ms"]
        actor = turn["actor"] if event_type != "tool_result" else "system"
        expected_stop = None
        observed_stop = None
        if spec.expected_action == "yield" and turn["actor"] == "user":
            expected_stop = [
                start_ms,
                start_ms + spec.stop_after_ms,
            ]
            previous = segments[max(0, spec.turn_index - 1)]
            observed_stop = previous.get("observed_stop_ms")
        if event_type == "tool_result":
            start_ms = min(cursor_ms + 180, end_ms + 240)
            end_ms = start_ms
        events.append(
            {
                "id": f"{session_id}_e{index + 1:03d}",
                "session_id": session_id,
                "type": event_type,
                "actor": actor,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "expected_action": spec.expected_action,
                "actual_action": "pending",
                "status": "pending",
                "task_version": spec.task_version,
                "details": {
                    "turn_index": spec.turn_index,
                    "stop_after_ms": spec.stop_after_ms,
                    "expected_stop_window_ms": expected_stop,
                    "observed_stop_ms": observed_stop,
                    "observation_source": "synthetic_schedule",
                    "interaction": blueprint.turns[spec.turn_index].interaction,
                    "timing_kind": "scheduled_not_live_observation",
                },
            }
        )

    return events


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _contains_chinese(value: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", value)) and len(
        re.findall(r"[\u4e00-\u9fff]", value)
    ) >= 12


def _clamp_int(value: Any, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = minimum
    return max(minimum, min(maximum, number))


def _normalize_action(value: Any) -> str:
    if value in {"continue", "hold", "yield", "backchannel", "suppress"}:
        return value
    return "hold"
