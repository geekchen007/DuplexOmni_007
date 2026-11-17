"""API request and model-output schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


ActionLabel = Literal["continue", "hold", "yield", "backchannel", "suppress"]


class TaskCreate(BaseModel):
    """Production batch recipe submitted by an operator."""

    title: str = Field(default="路线播报中改口", min_length=2, max_length=80)
    template_version: str = Field(
        default="custom@1",
        max_length=80,
        pattern=r"^[a-z][a-z0-9-]*@[1-9][0-9]*$",
    )
    mode: Literal["真人双轨", "脚本合成", "混合生产"] = "脚本合成"
    behavior_profile: Literal[
        "rich", "natural", "backchannel", "interruption", "interjection", "pause"
    ] = "rich"
    language: str = Field(default="zh-CN", max_length=32)
    scenario: str = Field(
        default=(
            "助手正在播报机场路线。用户在中途说“等等，改去酒店”。"
            "助手停止旧播报，等待用户说完，再更新任务并播报酒店路线。"
        ),
        min_length=10,
        max_length=1200,
    )
    target_events: int = Field(default=3, ge=1, le=50)


class SessionGenerateRequest(BaseModel):
    """Request one real model-backed session for a task."""

    task_id: str


class SessionCreateRequest(BaseModel):
    """Create a placeholder for human or imported recordings."""

    task_id: str | None = None
    title: str = Field(default="真人双轨会话", min_length=2, max_length=80)
    origin: Literal["human", "hybrid"] = "human"
    language: str = Field(default="zh-CN", max_length=32)


class EventPatch(BaseModel):
    """A reviewed event update using an optimistic revision check."""

    revision: int = Field(ge=1)
    expected_action: ActionLabel | None = None
    status: Literal["pending", "approved", "rework"] | None = None
    review_note: str | None = Field(default=None, max_length=500)
    reviewer: str = Field(default="reviewer", min_length=1, max_length=80)


class ReleaseCreateRequest(BaseModel):
    """Compile approved sessions into an immutable package."""

    name: str = Field(default="route-interrupt", min_length=2, max_length=80)
    language: str = Field(default="zh-CN", max_length=32)


class TurnSpec(BaseModel):
    """One spoken turn returned by the dialogue model."""

    actor: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=240)
    interaction: Literal[
        "normal", "backchannel", "interruption", "interjection", "pause"
    ] = "normal"
    overlap_ms: int = Field(default=0, ge=0, le=1200)
    pause_ms: int = Field(default=140, ge=0, le=3000)
    task_version: int = Field(default=1, ge=1, le=99)


class EventSeed(BaseModel):
    """One event declaration returned by the dialogue model."""

    type: str = Field(min_length=2, max_length=64)
    turn_index: int = Field(ge=0, le=20)
    expected_action: ActionLabel
    task_version: int = Field(default=1, ge=1, le=99)
    stop_after_ms: int = Field(default=500, ge=100, le=1500)


class DialogueBlueprint(BaseModel):
    """Validated structure produced before any audio is rendered."""

    title: str = Field(min_length=2, max_length=80)
    context: str = Field(min_length=4, max_length=500)
    turns: list[TurnSpec] = Field(min_length=4, max_length=12)
    events: list[EventSeed] = Field(min_length=1, max_length=20)
