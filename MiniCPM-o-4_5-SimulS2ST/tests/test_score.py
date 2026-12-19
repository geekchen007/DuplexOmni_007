"""Offline checks for serial playback reconstruction and latency summaries."""

import unittest

from evaluation.score import (
    AudioChunk,
    delay_summary,
    nearest_rank,
    serial_playback,
)


class ScoreTests(unittest.TestCase):
    """Keep silence, late readiness, and serialization in the timing result."""

    def test_serial_playback_preserves_wait_and_gap(self) -> None:
        """A later chunk waits for the previous one; a late one creates silence."""
        spans = serial_playback(
            [
                AudioChunk(ready_ms=100, sample_count=16000),
                AudioChunk(ready_ms=500, sample_count=8000),
                AudioChunk(ready_ms=2500, sample_count=16000),
            ],
            sample_rate=16000,
        )
        self.assertEqual(
            [(span.start_ms, span.end_ms) for span in spans],
            [(100.0, 1100.0), (1100.0, 1600.0), (2500.0, 3500.0)],
        )

    def test_rejects_empty_or_invalid_pcm(self) -> None:
        """No fabricated sample can enter the playback timeline."""
        with self.assertRaisesRegex(ValueError, "positive integer"):
            serial_playback([AudioChunk(ready_ms=0, sample_count=0)], 16000)
        with self.assertRaisesRegex(ValueError, "finite"):
            serial_playback([AudioChunk(ready_ms=float("nan"), sample_count=1)], 16000)

    def test_nearest_rank_percentiles(self) -> None:
        """Percentiles use the smallest observed value at or above the rank."""
        values = [40.0, 10.0, 30.0, 20.0]
        self.assertEqual(nearest_rank(values, 50), 20.0)
        self.assertEqual(nearest_rank(values, 95), 40.0)
        self.assertEqual(delay_summary(values), (25.0, 20.0, 40.0))


if __name__ == "__main__":
    unittest.main()
