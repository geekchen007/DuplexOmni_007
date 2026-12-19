"""Recompute serial playback timing independently of the inference loop."""

from dataclasses import dataclass
from math import ceil, isfinite
from statistics import fmean


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """A contiguous PCM range and the clock value at which it became ready."""

    ready_ms: float
    sample_count: int


@dataclass(frozen=True, slots=True)
class PlaybackSpan:
    """One serial playback interval in the same clock as ``ready_ms``."""

    ready_ms: float
    start_ms: float
    end_ms: float


def serial_playback(
    chunks: list[AudioChunk], sample_rate: int
) -> list[PlaybackSpan]:
    """Pace PCM one chunk at a time without overlap or dropping clock gaps."""
    if type(sample_rate) is not int or sample_rate <= 0:
        raise ValueError("sample_rate must be a positive integer")
    spans = []
    previous_end = 0.0
    for chunk in chunks:
        if not isfinite(chunk.ready_ms) or chunk.ready_ms < 0:
            raise ValueError("ready_ms must be finite and non-negative")
        if type(chunk.sample_count) is not int or chunk.sample_count <= 0:
            raise ValueError("sample_count must be a positive integer")
        start = max(float(chunk.ready_ms), previous_end)
        end = start + chunk.sample_count * 1000.0 / sample_rate
        spans.append(PlaybackSpan(float(chunk.ready_ms), start, end))
        previous_end = end
    return spans


def nearest_rank(values: list[float], percent: float) -> float:
    """Return the nearest-rank percentile for latency reporting."""
    if not values:
        raise ValueError("no values")
    if not 0 < percent <= 100:
        raise ValueError("percent must be in (0, 100]")
    if any(not isfinite(value) for value in values):
        raise ValueError("unresolved latency")
    ordered = sorted(values)
    return ordered[ceil(percent / 100 * len(ordered)) - 1]


def delay_summary(delays_ms: list[float]) -> tuple[float, float, float]:
    """Return mean, nearest-rank P50 and nearest-rank P95 in milliseconds."""
    if not delays_ms or any(
        not isfinite(value) or value < 0 for value in delays_ms
    ):
        raise ValueError("delays must be finite and non-negative")
    return (
        fmean(delays_ms),
        nearest_rank(delays_ms, 50),
        nearest_rank(delays_ms, 95),
    )
