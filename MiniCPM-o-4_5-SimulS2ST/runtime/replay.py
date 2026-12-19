"""Replay-side input chunking and the append-only event protocol."""

from collections.abc import Sequence
import json
from math import isfinite
from pathlib import Path
from threading import Lock
from typing import Any


EVENT_NAMES = frozenset(
    {
        "input_arrived",
        "model_read",
        "text_committed",
        "first_code",
        "pcm_ready",
        "audio_played",
        "eof",
        "finished",
        "error",
    }
)
PCM_EVENTS = frozenset({"pcm_ready", "audio_played"})


def source_chunks(
    samples: Sequence[Any], sample_rate: int, chunk_ms: int = 1000
) -> list[tuple[Any, float]]:
    """Split source audio on clock boundaries without dropping a short tail."""
    if type(sample_rate) is not int or sample_rate <= 0:
        raise ValueError("sample_rate must be a positive integer")
    if type(chunk_ms) is not int or chunk_ms <= 0:
        raise ValueError("chunk_ms must be a positive integer")
    if sample_rate * chunk_ms % 1000:
        raise ValueError("chunk duration must be an exact number of samples")
    chunk_samples = sample_rate * chunk_ms // 1000
    chunks = []
    for start in range(0, len(samples), chunk_samples):
        end = min(start + chunk_samples, len(samples))
        chunks.append(
            (samples[start:end], end * 1000.0 / sample_rate)
        )
    return chunks


class EventLog:
    """Write JSONL records with per-talk sequence numbers and monotonic clocks."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._sequence: dict[str, int] = {}
        self._source: dict[str, float] = {}
        self._wall: dict[str, float] = {}
        self._lock = Lock()
        if path is not None:
            if path.exists() and path.stat().st_size:
                raise FileExistsError(f"event log already exists: {path}")
            path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _clock(name: str, value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a number")
        if not isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and non-negative")
        return float(value)

    @staticmethod
    def _pcm_range(start: Any, end: Any) -> tuple[int, int]:
        if type(start) is not int or type(end) is not int:
            raise ValueError("PCM bounds must be integers")
        if start < 0 or end <= start:
            raise ValueError("PCM range must be non-empty and non-negative")
        return start, end

    def record(
        self,
        *,
        talk_id: str,
        event: str,
        source_ms: float,
        wall_ms: float,
        phrase_id: str | None = None,
        text: str | None = None,
        pcm_start: int | None = None,
        pcm_end: int | None = None,
    ) -> dict[str, Any]:
        """Validate and append one event, returning the stored record."""
        if not isinstance(talk_id, str) or not talk_id:
            raise ValueError("talk_id must be a non-empty string")
        if event not in EVENT_NAMES:
            raise ValueError(f"unknown replay event: {event}")
        source = self._clock("source_ms", source_ms)
        wall = self._clock("wall_ms", wall_ms)
        if phrase_id is not None and (
            not isinstance(phrase_id, str) or not phrase_id
        ):
            raise ValueError("phrase_id must be a non-empty string")
        if event == "text_committed" and (
            not isinstance(text, str) or not text
        ):
            raise ValueError("text_committed requires non-empty text")
        if text is not None and not isinstance(text, str):
            raise ValueError("text must be a string")
        if event in PCM_EVENTS and (pcm_start is None or pcm_end is None):
            raise ValueError(f"{event} requires a PCM range")
        if (pcm_start is None) != (pcm_end is None):
            raise ValueError("PCM range requires both bounds")

        with self._lock:
            if source < self._source.get(talk_id, 0.0):
                raise ValueError("source_ms moved backwards")
            if wall < self._wall.get(talk_id, 0.0):
                raise ValueError("wall_ms moved backwards")
            sequence = self._sequence.get(talk_id, 0)
            row: dict[str, Any] = {
                "talk_id": talk_id,
                "seq": sequence,
                "event": event,
                "source_ms": source,
                "wall_ms": wall,
            }
            if phrase_id is not None:
                row["phrase_id"] = phrase_id
            if text is not None:
                row["text"] = text
            if pcm_start is not None and pcm_end is not None:
                row["pcm_start"], row["pcm_end"] = self._pcm_range(
                    pcm_start, pcm_end
                )
            if self.path is not None:
                with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            self._sequence[talk_id] = sequence + 1
            self._source[talk_id] = source
            self._wall[talk_id] = wall
            return row
