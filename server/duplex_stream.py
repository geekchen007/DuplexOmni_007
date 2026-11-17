"""Continuous browser PCM bridge and auditable Seeduplex stream recording."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
from contextlib import ExitStack
from typing import Any
from uuid import uuid4

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from server import database as db
from server.audio import resample_mono, sha256_json, write_dual_track
from server.config import get_settings
from server.seeduplex_service import SeeduplexError, SeeduplexService


router = APIRouter(prefix="/api/hybrid", tags=["continuous-duplex"])
MAX_MS = 600_000


class StreamError(ValueError):
    """Malformed, incomplete or excessively buffered streaming input."""


class DuplexCapture:
    """Retain raw streams and compile only client-confirmed assistant samples."""

    def __init__(self, task: dict, provider: dict, secret: str = "") -> None:
        self.session = db.create_session(
            title=task["title"], task_id=task["id"], origin="hybrid",
            language=task["language"], scenario=task["scenario"], status="draft",
        )
        self.session_id = self.session["id"]
        self.directory = get_settings().media_dir / "sessions" / self.session_id
        raw = self.directory / "stream"
        raw.mkdir(parents=True, exist_ok=True)
        self._files = ExitStack()
        try:
            self.user_file = self._files.enter_context((raw / "user.pcm").open("wb"))
            self.assistant_file = self._files.enter_context((raw / "assistant.pcm").open("wb"))
            self.journal = self._files.enter_context((raw / "events.jsonl").open("w", encoding="utf-8"))
            self.playback_file = self._files.enter_context((raw / "playback.jsonl").open("w", encoding="utf-8"))
        except OSError:
            self._files.close()
            raise
        self._secret = secret
        self.spans: list[dict] = []
        self.chunks: dict[int, dict] = {}
        self.reports: dict[int, dict] = {}
        self.responses: dict[str, dict] = {}
        self.transcript: list[dict] = []
        self.notices: list[dict] = []
        self.user_bytes = 0
        self.output_bytes = 0
        self.last_input_ms = 0.0
        self.last_input_start = -20.0
        self.generation = 0
        self.chunk_id = 0
        self.response_key: str | None = None
        self.rejected_ids: set[str] = set()
        self.block_audio = False
        self.asr_start_ms = 0.0
        self.asr_index = 0
        self.has_gap = False
        self.greeting_text: str | None = None
        self.closed = False
        self.meta = {
            "provider": "doubao-seeduplex", "speech_model": provider.get("model"),
            "voice": provider.get("voice"), "capture_mode": "human_ai_streaming",
            "timing_source": "browser_audio_clock_uncalibrated",
        }
        db.update_session(self.session_id, model_meta_json=json.dumps(self.meta))

    def log(self, event: dict) -> None:
        """Append sanitized provider and control events without audio duplication."""
        text = json.dumps(event, ensure_ascii=False)
        if self._secret:
            text = text.replace(self._secret, "[REDACTED]")
        self.journal.write(text + "\n")
        self.journal.flush()

    def record_input(self, packet: bytes) -> bytes:
        """Accept an eight-byte millisecond clock followed by one 20 ms PCM frame."""
        if len(packet) != 648:
            raise StreamError("麦克风音频帧必须为 20 ms、16 kHz PCM16")
        start_ms = struct.unpack_from("<d", packet)[0]
        if not math.isfinite(start_ms) or not 0 <= start_ms <= MAX_MS - 20:
            raise StreamError("麦克风时间戳无效或会话超过十分钟")
        if start_ms < self.last_input_start + 19:
            raise StreamError("麦克风时间轴倒退或重复")
        if self.user_bytes + 640 > 19_200_000:
            raise StreamError("麦克风流超过十分钟上限")
        pcm = packet[8:]
        if self.spans and abs(start_ms - self.last_input_ms) <= 2:
            self.spans[-1]["length"] += len(pcm)
        else:
            span = {"start_ms": start_ms, "offset": self.user_bytes, "length": len(pcm)}
            self.spans.append(span)
            self.log({"type": "capture.input_span", **span})
        self.user_file.write(pcm)
        self.user_bytes += len(pcm)
        self.last_input_start = start_ms
        self.last_input_ms = start_ms + 20
        return pcm

    def _response_id(self, event: dict) -> str:
        return str(
            event.get("reply_id") or event.get("response_id")
            or (event.get("response") or {}).get("id") or ""
        )[:128]

    def _response(self, event: dict) -> dict:
        key = self._response_id(event) or self.response_key
        if not key:
            key = f"response_{self.generation}_{len(self.responses) + 1}"
        self.response_key = key
        return self.responses.setdefault(key, {"text": "", "done": False, "samples": 0})

    def provider_event(self, event: dict) -> list[dict]:
        """Forward audio immediately; recognition notices clear old playback."""
        kind = event.get("type", "")
        reply_id = self._response_id(event)
        if kind == "response.output_audio.delta":
            try:
                pcm = base64.b64decode(event.get("delta", ""), validate=True)
            except (ValueError, TypeError) as exc:
                raise StreamError("豆包返回了无效 PCM 音频") from exc
            if not pcm or len(pcm) % 2 or len(pcm) > 480_000:
                raise StreamError("豆包音频块长度无效")
            if self.output_bytes + len(pcm) > 64 * 1024 * 1024:
                raise StreamError("输出音频超过采集容量")
            self.chunk_id += 1
            forwarded = not self.block_audio and reply_id not in self.rejected_ids
            if reply_id in self.rejected_ids:
                response = self.responses[reply_id]
                response_key = reply_id
            else:
                response = self._response(event)
                response_key = self.response_key
            response["samples"] += len(pcm) // 2
            chunk = {
                "id": self.chunk_id, "offset": self.output_bytes,
                "samples": len(pcm) // 2, "generation": self.generation,
                "response_id": response_key, "forwarded": forwarded,
            }
            self.chunks[self.chunk_id] = chunk
            self.assistant_file.write(pcm)
            self.output_bytes += len(pcm)
            self.log({"type": kind, **chunk})
            if not forwarded:
                return []
            return [{
                "type": "audio", "id": self.chunk_id,
                "generation": self.generation, "audio": event["delta"],
            }]
        self.log({"clock_ms": self.last_input_ms, **event})
        if kind == "error":
            raise SeeduplexError("豆包会话错误：" + str(event.get("message", event.get("error", "unknown"))))
        if kind == "conversation.item.input_audio_transcription.started":
            old_generation = self.generation
            if self.response_key:
                self.rejected_ids.add(self.response_key)
            self.block_audio = True
            self.response_key = None
            self.generation += 1
            self.asr_index += 1
            self.asr_start_ms = self.last_input_ms
            self.notices.append({
                "generation": old_generation, "clock_ms": self.last_input_ms,
            })
            return [{"type": "interrupt", "generation": self.generation,
                     "source": "seeduplex_asr_started"}]
        if kind.startswith("conversation.item.input_audio_transcription."):
            text = str(event.get("text") or event.get("delta") or "")[:4000]
            final = kind.endswith("completed")
            if final:
                self.transcript.append({
                    "actor": "user", "text": text,
                    "start_ms": round(self.asr_start_ms),
                    "end_ms": round(max(self.asr_start_ms, self.last_input_ms)),
                    "source": "seeduplex_asr_notice", "speech_onset_measured": False,
                })
            return [{"type": "transcript", "actor": "user", "text": text,
                     "key": f"user_{self.asr_index}", "final": final}]
        if reply_id and reply_id in self.rejected_ids:
            return []
        if kind == "response.output_audio.started":
            self.block_audio = False
            response = self._response(event)
            if self.greeting_text:
                response["text"] = self.greeting_text
                self.greeting_text = None
                return [{"type": "transcript", "actor": "assistant",
                         "text": response["text"], "key": self.response_key,
                         "final": True}]
        elif kind.startswith("response.output_text."):
            response = self._response(event)
            text = str(event.get("text") or event.get("delta") or "")[:8000]
            previous = response["text"]
            response["text"] = text if text.startswith(previous) or kind.endswith("done") else previous + text
            return [{"type": "transcript", "actor": "assistant",
                     "text": response["text"], "key": self.response_key,
                     "final": kind.endswith("done")}]
        elif kind == "response.output_audio.done" and self.response_key:
            self.responses[self.response_key]["done"] = True
        elif kind == "response.canceled":
            return [{"type": "interrupt", "generation": self.generation,
                     "source": "provider_canceled"}]
        return [{"type": "provider", "event": kind}]

    def playback_reports(self, records: list[dict]) -> None:
        """Validate sample counts and append immutable playback confirmations."""
        if not isinstance(records, list) or len(records) > 64:
            raise StreamError("播放确认数量无效")
        for record in records:
            if not isinstance(record, dict):
                raise StreamError("播放确认必须为对象")
            chunk = self.chunks.get(record.get("id"))
            played = record.get("played_samples")
            start = record.get("start_ms")
            reason = record.get("reason")
            if (
                not chunk or not chunk["forwarded"]
                or not isinstance(played, int) or not 0 <= played <= chunk["samples"]
                or not isinstance(start, (float, int)) or not math.isfinite(start)
                or not 0 <= start <= MAX_MS
                or reason not in {"ended", "provider_interrupt", "user_end", "transport_error"}
                or start + played / 24 > MAX_MS + 1000
            ):
                raise StreamError("播放确认超出音频块或时间范围")
            accepted = {"id": chunk["id"], "played_samples": played,
                        "start_ms": start, "reason": reason}
            old = self.reports.get(chunk["id"])
            if old and old != accepted:
                raise StreamError("已确认播放记录不能覆盖")
            if not old:
                self.reports[chunk["id"]] = accepted
                self.playback_file.write(json.dumps(accepted) + "\n")
                self.playback_file.flush()

    def finish(
        self, reason: str, *, last_chunk: int | None = None, error: str | None = None,
    ) -> dict:
        """Freeze confirmed tracks; uncertain or disconnected recordings need rework."""
        if self.closed:
            return db.get_session(self.session_id)
        self.closed = True
        self._files.close()
        raw = self.directory / "stream"
        user = (raw / "user.pcm").read_bytes()
        assistant = (raw / "assistant.pcm").read_bytes()
        user_segments = [
            (round(span["start_ms"]), resample_mono(
                np.frombuffer(user[span["offset"]:span["offset"] + span["length"]], dtype="<i2").astype(np.float32) / 32768,
                16_000,
            )) for span in self.spans
        ]
        assistant_segments = []
        reply_intervals: dict[str, list[tuple[float, float, int]]] = {}
        for chunk_id, report in self.reports.items():
            if not report["played_samples"]:
                continue
            chunk = self.chunks[chunk_id]
            offset = chunk["offset"]
            end = offset + report["played_samples"] * 2
            samples = np.frombuffer(assistant[offset:end], dtype="<i2").astype(np.float32) / 32768
            assistant_segments.append((round(report["start_ms"]), samples))
            reply_intervals.setdefault(chunk["response_id"], []).append((
                report["start_ms"], report["start_ms"] + len(samples) / 24, len(samples),
            ))
        transcript = list(self.transcript)
        for key, intervals in reply_intervals.items():
            response = self.responses[key]
            transcript.append({
                "actor": "assistant", "text": response["text"],
                "start_ms": round(min(item[0] for item in intervals)),
                "end_ms": round(max(item[1] for item in intervals)),
                "source": "seeduplex_stream_generated_text",
                "playback_truncated": sum(item[2] for item in intervals) < response["samples"] or not response["done"],
                "text_is_full_generated_reply": True,
            })
        transcript.sort(key=lambda item: item["start_ms"])
        events = []
        for turn in self.transcript:
            if turn["text"]:
                events.append({
                    "type": "user_speech", "actor": "user",
                    "start_ms": turn["start_ms"], "end_ms": turn["end_ms"],
                    "expected_action": "hold", "actual_action": "pending",
                    "details": {"observation_source": "seeduplex_stream", "trigger_source": "provider_asr", "speech_onset_measured": False},
                })
        for notice in self.notices:
            stopped = [
                report for chunk_id, report in self.reports.items()
                if self.chunks[chunk_id]["generation"] == notice["generation"]
                and report["reason"] == "provider_interrupt" and report["played_samples"]
            ]
            if stopped:
                clock = round(max(item["start_ms"] + item["played_samples"] / 24 for item in stopped))
                events.append({
                    "type": "stream_interruption", "actor": "system",
                    "start_ms": clock, "end_ms": clock,
                    "expected_action": "yield", "actual_action": "yield",
                    "details": {"observation_source": "seeduplex_stream", "trigger_source": "provider_asr_started", "speech_onset_measured": False},
                })
        required = [
            chunk_id for chunk_id, chunk in self.chunks.items()
            if chunk["forwarded"] and (last_chunk is None or chunk_id <= last_chunk)
        ]
        missing = sum(chunk_id not in self.reports for chunk_id in required)
        has_human = any(item["text"].strip() for item in self.transcript)
        incomplete = reason != "user_end" or missing or self.has_gap or not has_human or not assistant_segments
        duration = round(max(
            self.last_input_ms,
            max((start + len(samples) / 24 for start, samples in assistant_segments), default=0),
        )) + 200
        tracks = write_dual_track(
            self.directory, duration_ms=duration,
            user_segments=user_segments, assistant_segments=assistant_segments,
        )
        for role, item in tracks["tracks"].items():
            item["url"] = f"/media/sessions/{self.session_id}/{item['path']}"
            item["role"] = role
        if not events:
            events.append({"type": "stream_end", "actor": "system", "start_ms": duration - 200,
                           "end_ms": duration - 200, "expected_action": "hold", "actual_action": "pending", "details": {"observation_source": "seeduplex_stream"}})
        for index, event in enumerate(events):
            event.update(id=f"{self.session_id}_stream_{index + 1}", status="pending", task_version=1)
        self.meta.update({
            "end_reason": reason, "missing_playback_chunks": missing,
            "input_frames": self.user_bytes // 640, "audio_chunks": self.chunk_id,
            "input_gap": self.has_gap, "user_spans": self.spans,
            "raw_events": "stream/events.jsonl", "playback_log": "stream/playback.jsonl",
        })
        manifest = {
            "schema_version": "1.0", "session_id": self.session_id, "origin": "hybrid",
            "template_version": self.session["template_version"],
            "capture_mode": "human_ai_streaming", "sample_rate": 24_000,
            "duration_ms": duration, "turns": transcript, "events": events,
            "tracks": tracks["tracks"], "stream_meta": self.meta,
        }
        manifest["manifest_hash"] = sha256_json(manifest)
        (self.directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        db.replace_events(self.session_id, events)
        db.update_session(
            self.session_id, status="rework" if incomplete else "in_review",
            tracks_json=json.dumps(tracks), transcript_json=json.dumps(transcript, ensure_ascii=False),
            manifest_json=json.dumps(manifest, ensure_ascii=False),
            model_meta_json=json.dumps(self.meta, ensure_ascii=False), error=error,
        )
        return db.get_session(self.session_id)


@router.websocket("/stream/{task_id}")
async def stream(websocket: WebSocket, task_id: str) -> None:
    """Keep one Seeduplex connection open while microphone and speaker run together."""
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host")
    if origin and origin not in {f"http://{host}", f"https://{host}"}:
        await websocket.close(code=1008)
        return
    task = db.get_task(task_id)
    provider = SeeduplexService()
    if not task or task["mode"] != "混合生产" or not provider.configured:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    capture: DuplexCapture | None = None
    reason = "transport_error"
    error = None
    last_chunk = None
    tasks: list[asyncio.Task] = []
    try:
        instructions = (
            "你是豆包，正在与真人连续语音聊天。自然倾听和回应，允许用户附和和插话，"
            "不要等待按钮确认。用户还在说或犹豫时不要抢话；明确改口时以新要求为准。"
            "简短回答，一次问一个问题，不要扮演用户。没有真实业务工具，不声称下单或付款。"
            f"任务背景：{task['scenario']}"
        )
        async with provider.open_stream(instructions=instructions) as (native, created, logid):
            capture = DuplexCapture(task, provider.status(), provider.settings.api_key)
            capture.meta.update(native_session_id=created.get("session", {}).get("id"), logid=logid)
            await websocket.send_json({"type": "ready", "session_id": capture.session_id, "model": provider.status().get("model")})
            queue: asyncio.Queue = asyncio.Queue(maxsize=100)
            finishing = False

            async def send_native(kind: str, **fields: Any) -> None:
                await native.send(json.dumps({
                    "type": kind, "event_id": uuid4().hex, **fields,
                }))

            async def browser_input() -> None:
                nonlocal last_chunk, finishing
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        raise WebSocketDisconnect()
                    if message.get("bytes") is not None:
                        pcm = capture.record_input(message["bytes"])
                        try:
                            queue.put_nowait(("audio", pcm))
                        except asyncio.QueueFull as exc:
                            raise StreamError("上行音频积压超过两秒，请检查网络后重新连接") from exc
                        continue
                    text = message.get("text", "")
                    if len(text) > 32_000:
                        raise StreamError("控制消息过大")
                    event = json.loads(text)
                    kind = event.get("type")
                    if kind == "playback":
                        capture.playback_reports(event.get("records"))
                    elif kind in {"mute", "unmute"}:
                        await queue.put((kind, None))
                        capture.log({"type": "capture." + kind, "clock_ms": capture.last_input_ms})
                    elif kind == "finish":
                        last_chunk = event.get("last_received_chunk")
                        if not isinstance(last_chunk, int) or not 0 <= last_chunk <= capture.chunk_id:
                            raise StreamError("结束时的音频序号无效")
                        finishing = True
                        await queue.put(("finish", None))
                        return
                    else:
                        raise StreamError("未知的流式控制消息")

            async def upload() -> None:
                next_send = asyncio.get_running_loop().time()
                muted = False
                while True:
                    try:
                        kind, data = await asyncio.wait_for(queue.get(), 2)
                    except TimeoutError:
                        if not muted:
                            muted = True
                            capture.has_gap = True
                            capture.log({"type": "capture.input_gap", "clock_ms": capture.last_input_ms})
                            await send_native("input_audio_mute.commit")
                            await websocket.send_json({"type": "warning", "message": "麦克风流暂停，请保持页面前台；已暂停上行保活。"})
                        continue
                    if kind == "finish":
                        await send_native("input_audio_mute.commit")
                        await send_native("session.close")
                        return
                    if kind == "mute":
                        muted = True
                        await send_native("input_audio_mute.commit")
                        continue
                    if kind == "unmute" or muted:
                        muted = False
                        await send_native("input_audio_unmute.commit")
                        next_send = asyncio.get_running_loop().time()
                        if kind == "unmute":
                            continue
                    now = asyncio.get_running_loop().time()
                    if now - next_send > 0.1:
                        next_send = now
                    await asyncio.sleep(max(0, next_send - now))
                    await send_native("input_audio_buffer.append", audio=base64.b64encode(data).decode())
                    next_send += 0.020

            async def receive() -> None:
                while True:
                    event = json.loads(await native.recv())
                    for message in capture.provider_event(event):
                        await websocket.send_json(message)
                    if event.get("type") == "session.closed":
                        return

            capture.greeting_text = "你好，我是豆包。很高兴和你聊天，你想先聊些什么？"
            await send_native("speech_text_buffer.commit", text=capture.greeting_text)
            reader = asyncio.create_task(browser_input())
            sender = asyncio.create_task(upload())
            receiver = asyncio.create_task(receive())
            tasks = [reader, sender, receiver]
            async with asyncio.timeout(600):
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for completed in done:
                    completed.result()
                if finishing:
                    await asyncio.wait_for(asyncio.shield(sender), 4)
                    await asyncio.wait_for(asyncio.shield(receiver), 3)
                    reason = "user_end"
                else:
                    raise StreamError("豆包连接意外结束")
    except (Exception, asyncio.CancelledError) as exc:
        if isinstance(exc, asyncio.CancelledError):
            reason = "server_cancelled"
        error = str(exc) or type(exc).__name__
        if provider.settings.api_key:
            error = error.replace(provider.settings.api_key, "[REDACTED]")
        if not isinstance(exc, (SeeduplexError, StreamError, WebSocketDisconnect, TimeoutError)):
            error = "流式连接中断：" + type(exc).__name__
    finally:
        for pending in tasks:
            if not pending.done():
                pending.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if capture:
            result = capture.finish(reason, last_chunk=last_chunk, error=error)
            try:
                await websocket.send_json({"type": "saved", "session_id": result["id"], "status": result["status"], "error": error})
            except (RuntimeError, WebSocketDisconnect, OSError):
                pass
        else:
            try:
                await websocket.send_json({"type": "error", "message": error or "无法创建豆包会话"})
            except (RuntimeError, WebSocketDisconnect, OSError):
                pass
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect, OSError):
            pass
