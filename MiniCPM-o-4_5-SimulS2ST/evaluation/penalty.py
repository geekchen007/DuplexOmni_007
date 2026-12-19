"""Reference-sentence aggregation after alignment and scoring."""

from math import isfinite
from statistics import fmean


def sentence_scores(
    rows: list[tuple[float, float] | None], settings: dict[str, float]
) -> tuple[float, float]:
    """Average latency (ms) and XCOMET. None denotes a confirmed missing output."""
    if not rows:
        raise ValueError("no reference sentences")
    missing = (settings["missing_latency_ms"], settings["missing_xcomet"])
    pairs = [missing if row is None else row for row in rows]
    if any(not isfinite(x) for pair in pairs for x in pair):
        raise ValueError("unresolved score or timestamp")
    return fmean(delay for delay, _ in pairs), fmean(score for _, score in pairs)
