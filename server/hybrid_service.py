"""Human microphone turns with model replies and reported browser playback."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Literal

import soundfile as sf
from pydantic import BaseModel, Field, ValidationError

from server import database as db
from server.audio import (
    read_mono,
    resample_mono,
    sha256_json,
    trim_samples,
    write_dual_track,
)
from server.config import get_settings
from server.seeduplex_service import SeeduplexService, VoiceTurnResult


MAX_SESSION_MS = 600_000
KINDS = {"normal", "backchannel", "interruption", "interjection"}


class HybridError(ValueError):
    """A capture request cannot be applied without corrupting the session."""


class PlaybackRecord(BaseModel):
    """Browser playback scheduling, not hardware-calibrated acoustic timing."""

    reply_id: str = Field(min_length=1, max_length=64)
    start_ms: int = Field(ge=0, le=MAX_SESSION_MS)
    played_ms: int = Field(ge=0, le=120_000)
    reason: Literal["ended", "interruption", "interjection", "finish", "error"]


class HybridService:
    """Persist human/AI exchanges, retaining only reported assistant playback."""

    def __init__(self, model: SeeduplexService | None = None) -> None:
        self.model = model or SeeduplexService()

    async def start(self, task_id: str) -> dict[str, Any]:
        """Create a hybrid capture and let the AI ask the opening question."""
        task = db.get_task(task_id)
        if not task or task["mode"] != "混合生产":
            raise HybridError("请选择混合生产任务后开始真人 × AI 对话")
        if not self.model.configured:
            raise HybridError("豆包 Seeduplex 尚未配置，无法启动语音助手")
        session = db.create_session(
            task_id=task_id, title=task["title"], origin="hybrid",
            language=task["language"], scenario=task["scenario"], status="draft",
        )
        provider = self.model.status()
        session["model_meta"] = {
            "provider": "doubao-seeduplex", "speech_model": provider["model"],
            "voice": provider.get("voice"), "protocol": provider.get("protocol"),
        }
        state: dict[str, Any] = {"replies": [], "users": [], "playback": []}
        self._save(session, state)
        try:
            greeting = "你好，我是豆包，很高兴和你聊天。你想先聊些什么？"
            path = self._directory(session["id"]) / "turns/reply_001.wav"
            result = await self.model.speak_greeting(
                text=greeting, output_wav=path,
                instructions=self._instructions(session, "normal"),
            )
            reply = self._record_reply(session, state, result, path, "greeting")
            self._save(session, state)
        except Exception as exc:
            db.update_session(session["id"], status="failed", error=str(exc)[:500])
            raise
        return {"session_id": session["id"], "reply": reply}

    async def turn(
        self, session_id: str, *, turn_id: str, input_wav: Path,
        start_ms: int, kind: str, playback: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Transcribe one real recording, then generate only the assistant side."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", turn_id):
            raise HybridError("录音请求标识无效")
        if kind not in KINDS or not 0 <= start_ms <= MAX_SESSION_MS:
            raise HybridError("录音类型或开始时间无效")
        session, state = self._load(session_id)
        self._merge_playback(state, playback)
        if session["model_meta"].get("provider") != "doubao-seeduplex":
            raise HybridError("这是旧版采集会话，请保存后从任务台创建豆包新会话")
        user = next(
            (turn for turn in state["users"] if turn["id"] == turn_id), None
        )
        if user:
            if user["kind"] != kind or user["start_ms"] != start_ms:
                raise HybridError("同一请求不能修改录音时间或交互类型")
            reply = next(
                (item for item in state["replies"]
                 if item["id"] == user.get("reply_id")), None,
            )
            self._save(session, state)
            return {"session_id": session_id, "user_text": user["text"], "reply": reply}
        if len(state["users"]) >= 20:
            raise HybridError("单次采集最多 20 轮，请结束并开始新会话")
        directory = self._directory(session_id) / "turns"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"user_{turn_id}.wav"
        source = target if target.exists() else input_wav
        samples, rate = read_mono(source)
        duration_ms = round(len(samples) * 1000 / rate)
        if duration_ms > 120_000 or start_ms + duration_ms > MAX_SESSION_MS:
            raise HybridError("单段录音限两分钟，会话时间轴限十分钟")
        if not target.exists():
            shutil.copy2(input_wav, target)
        voice_input = directory / f"seed_input_{turn_id}.wav"
        sf.write(
            voice_input, resample_mono(samples, rate, 16_000),
            16_000, subtype="PCM_16",
        )
        output = directory / (
            f"unplayed_{turn_id}.wav" if kind == "backchannel"
            else f"reply_{len(state['replies']) + 1:03d}.wav"
        )
        options = {"transcription_only": True} if kind == "backchannel" else {}
        try:
            result = await self.model.transcribe_and_reply(
                input_wav=voice_input, output_wav=output,
                instructions=self._instructions(session, kind),
                history=self._history(state), **options,
            )
        finally:
            voice_input.unlink(missing_ok=True)
        text = result.input_text.strip()
        reply = None if kind == "backchannel" else self._record_reply(
            session, state, result, output, "voice_reply"
        )
        user = {
            "id": turn_id, "text": text[:2000], "kind": kind,
            "start_ms": start_ms, "duration_ms": duration_ms,
            "path": f"turns/{target.name}", "complete": True,
            "reply_id": reply["id"] if reply else None,
            "asr_warning": "转写为空，请复核真实录音" if not text else None,
            "logid": result.logid,
            "unplayed_response_path": f"turns/{output.name}"
            if kind == "backchannel" and output.exists() else None,
        }
        state["users"].append(user)
        self._save(session, state)
        return {"session_id": session_id, "user_text": user["text"], "reply": reply}

    def finish(
        self, session_id: str, *, playback: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Compile independent tracks using human recordings and playback logs."""
        existing = db.get_session(session_id)
        if (
            existing
            and existing["model_meta"].get("capture_mode") == "human_ai_manual_capture"
            and existing["status"] in {"in_review", "approved", "rework", "published"}
        ):
            saved = existing["model_meta"]["hybrid_state"]
            previous = list(saved["playback"])
            self._merge_playback(saved, playback)
            if saved["playback"] != previous:
                raise HybridError("已结束会话不能补写新的播放记录")
            return existing
        session, state = self._load(session_id)
        self._merge_playback(state, playback)
        if not state["users"]:
            raise HybridError("请至少完成一段真人录音后再提交")
        if {item["id"] for item in state["replies"]} != {
            item["reply_id"] for item in state["playback"]
        }:
            raise HybridError("缺少助手播放记录，请回到当前采集页重试提交")
        directory = self._directory(session_id)
        user_segments = []
        assistant_segments = []
        transcript = []
        events = []
        for user in state["users"]:
            samples, rate = read_mono(directory / user["path"])
            user_segments.append((user["start_ms"], resample_mono(samples, rate)))
            transcript.append({
                "actor": "user", "text": user["text"], "start_ms": user["start_ms"],
                "end_ms": user["start_ms"] + user["duration_ms"], "source": "human_asr",
                "asr_warning": user.get("asr_warning"),
            })
            active = next(
                (item for item in state["playback"]
                 if item["start_ms"] <= user["start_ms"]
                 <= item["start_ms"] + item["played_ms"]),
                None,
            )
            actual = "pending"
            if active and user["kind"] == "backchannel":
                actual = "continue"
            elif active and active["reason"] in {"interruption", "interjection"}:
                actual = "yield"
            events.append({
                "id": f"{session_id}_{user['id']}",
                "type": (
                    user["kind"] if user["kind"] != "normal" else "human_utterance"
                ),
                "actor": "user", "start_ms": user["start_ms"],
                "end_ms": user["start_ms"] + user["duration_ms"],
                "expected_action": {
                    "backchannel": "continue", "normal": "hold",
                    "interruption": "yield", "interjection": "yield",
                }[user["kind"]],
                "actual_action": actual, "status": "pending", "task_version": 1,
                "details": {
                    "trigger_source": "operator_button",
                    "observation_source": "human_ai_manual_capture",
                    "timing_source": "browser_clock_uncalibrated",
                    "speech_onset_measured": False,
                    "asr_warning": user.get("asr_warning"),
                },
            })
        for record in state["playback"]:
            reply = next(
                item for item in state["replies"]
                if item["id"] == record["reply_id"]
            )
            samples, rate = read_mono(directory / reply["path"])
            played = min(record["played_ms"], reply["duration_ms"])
            assistant_segments.append(
                (record["start_ms"], trim_samples(resample_mono(samples, rate), played))
            )
            transcript.append({
                "actor": "assistant", "text": reply["text"],
                "start_ms": record["start_ms"],
                "end_ms": record["start_ms"] + played, "source": "generated_reply",
                "playback_truncated": played < reply["duration_ms"],
                "text_is_full_generated_reply": True,
            })
        if not any(record["played_ms"] for record in state["playback"]):
            raise HybridError("尚未播放过助手音频，请先播放后再提交")
        duration_ms = max(turn["end_ms"] for turn in transcript) + 200
        tracks = write_dual_track(
            directory, duration_ms=duration_ms,
            user_segments=user_segments, assistant_segments=assistant_segments,
        )
        for role, info in tracks["tracks"].items():
            info["url"] = f"/media/sessions/{session_id}/{info['path']}"
            info["role"] = role
        transcript.sort(key=lambda turn: turn["start_ms"])
        manifest = {
            "schema_version": "1.0", "session_id": session_id, "origin": "hybrid",
            "template_version": session["template_version"], "sample_rate": 24_000,
            "duration_ms": duration_ms, "turns": transcript, "events": events,
            "tracks": tracks["tracks"], "playback": state["playback"],
            "capture_mode": "human_ai_manual_capture",
        }
        manifest["manifest_hash"] = sha256_json(manifest)
        (directory / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._save(session, state)
        db.replace_events(session_id, events)
        db.update_session(
            session_id, status="in_review", tracks_json=json.dumps(tracks),
            transcript_json=json.dumps(transcript, ensure_ascii=False),
            manifest_json=json.dumps(manifest, ensure_ascii=False), error=None,
        )
        return db.get_session(session_id)

    def _record_reply(
        self, session: dict, state: dict, result: VoiceTurnResult,
        path: Path, source: str,
    ) -> dict[str, Any]:
        samples, rate = read_mono(path)
        if not 0 < len(samples) * 1000 / rate <= 120_000:
            raise HybridError("豆包音频时长无效或超过两分钟")
        reply = {
            "id": f"reply_{len(state['replies']) + 1:03d}",
            "text": result.assistant_text.strip(), "path": f"turns/{path.name}",
            "duration_ms": round(len(samples) * 1000 / rate),
            "url": f"/media/sessions/{session['id']}/turns/{path.name}",
            "logid": result.logid, "event_count": result.event_count,
            "provider": "doubao-seeduplex", "source": source,
        }
        state["replies"].append(reply)
        return reply

    def _instructions(self, session: dict, kind: str) -> str:
        return (
            "你是豆包中文语音聊天助手，正在与真人自然对话。"
            "每次简短回答，一次只问一个问题；根据用户实际语音继续追问。"
            "只扮演助手，不生成用户台词；用户犹豫时不要催促。"
            "旧的助手音频可能被打断，不能假定用户已经听完。"
            "工具未接入，不声称已经真实订位、付款或控制设备。"
            f"当前任务场景：{session['scenario']}。"
            f"本次交互：{kind}。"
            "interjection 是临时插问，请先简短回答再接回原主题；"
            "interruption 时以用户新要求为准，不继续旧要求。"
        )

    def _history(self, state: dict) -> list[dict[str, str]]:
        history = []
        for user in state["users"]:
            if not user["text"] or not user.get("reply_id"):
                continue
            reply = next(
                item for item in state["replies"] if item["id"] == user["reply_id"]
            )
            played = next(
                (item for item in state["playback"]
                 if item["reply_id"] == reply["id"]), None,
            )
            text = reply["text"]
            if not played or played["played_ms"] < reply["duration_ms"]:
                text = "上一段助手语音未完整播放，请根据用户的新输入继续。"
            history.extend([
                {"role": "user", "text": user["text"]},
                {"role": "assistant", "text": text or "上一轮助手已用语音回复。"},
            ])
        return history[-40:]

    def _load(self, session_id: str) -> tuple[dict, dict]:
        session = db.get_session(session_id)
        if (
            not session
            or session["model_meta"].get("capture_mode") != "human_ai_manual_capture"
        ):
            raise HybridError("不是有效的真人 × AI 采集会话")
        if session["status"] != "draft":
            raise HybridError("此会话已结束，不再接受录音或播放修改")
        return session, session["model_meta"]["hybrid_state"]

    def _merge_playback(self, state: dict, playback: list[dict]) -> None:
        if not isinstance(playback, list) or len(playback) > 21:
            raise HybridError("播放记录数量无效")
        for raw in playback:
            try:
                record = PlaybackRecord.model_validate(raw).model_dump()
            except ValidationError as exc:
                raise HybridError("播放记录格式无效") from exc
            reply = next(
                (item for item in state["replies"] if item["id"] == record["reply_id"]),
                None,
            )
            if (
                not reply
                or record["played_ms"] > reply["duration_ms"] + 50
                or record["start_ms"] + record["played_ms"] > MAX_SESSION_MS
            ):
                raise HybridError("播放记录超出已生成音频或会话时间范围")
            old = next(
                (item for item in state["playback"]
                 if item["reply_id"] == record["reply_id"]),
                None,
            )
            if old and old != record:
                raise HybridError("已保存的播放记录不能被覆盖")
            if not old:
                state["playback"].append(record)

    def _save(self, session: dict, state: dict) -> None:
        meta = {
            **session["model_meta"], "capture_mode": "human_ai_manual_capture",
            "hybrid_state": state,
        }
        session["model_meta"] = meta
        db.update_session(
            session["id"], model_meta_json=json.dumps(meta, ensure_ascii=False)
        )

    def _directory(self, session_id: str) -> Path:
        return get_settings().media_dir / "sessions" / session_id
