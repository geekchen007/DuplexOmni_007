"""Offline checks for source clocking and replay event integrity."""

import json
from pathlib import Path
import tempfile
import unittest

from runtime.replay import EventLog, source_chunks


class ReplayTests(unittest.TestCase):
    """Cover clock boundaries, silence, ordering, and required event fields."""

    def test_preserves_silence_and_short_tail(self) -> None:
        """PCM is not trimmed or padded to a full input unit."""
        audio = [0.0] * 15000
        chunks = source_chunks(audio, sample_rate=16000)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(len(chunks[0][0]), 15000)
        self.assertEqual(chunks[0][1], 937.5)
        self.assertEqual(sum(abs(x) for x in chunks[0][0]), 0.0)

    def test_chunks_follow_source_clock(self) -> None:
        """Clip samples on exact sample boundaries and retain the final duration."""
        audio = list(range(32001))
        chunks = source_chunks(audio, sample_rate=16000)
        self.assertEqual([len(pcm) for pcm, _ in chunks], [16000, 16000, 1])
        self.assertEqual([end for _, end in chunks], [1000.0, 2000.0, 2000.0625])
        self.assertEqual([x for pcm, _ in chunks for x in pcm], audio)

    def test_rejects_inexact_chunk_size(self) -> None:
        """Only exact sample counts are accepted as a clock unit."""
        with self.assertRaisesRegex(ValueError, "exact number"):
            source_chunks([], sample_rate=1100, chunk_ms=1)

    def test_event_log_is_auditable_jsonl(self) -> None:
        """Each talk has an independent sequence and persists every supplied field."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            log = EventLog(path)
            first = log.record(
                talk_id="acl-1",
                event="input_arrived",
                source_ms=1000,
                wall_ms=2.5,
            )
            second = log.record(
                talk_id="acl-1",
                event="pcm_ready",
                phrase_id="p-1",
                source_ms=1000,
                wall_ms=12.0,
                pcm_start=0,
                pcm_end=8000,
            )
            other = log.record(
                talk_id="acl-2",
                event="eof",
                source_ms=500,
                wall_ms=3.0,
            )
            rows = [
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
            ]

        self.assertEqual(first["seq"], 0)
        self.assertEqual(second["seq"], 1)
        self.assertEqual(other["seq"], 0)
        self.assertEqual(rows[1]["pcm_end"], 8000)
        self.assertEqual(rows[1]["phrase_id"], "p-1")

    def test_event_log_does_not_reuse_an_existing_file(self) -> None:
        """Resuming into an old log would repeat sequence numbers."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            path.write_text("{}\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                EventLog(path)

    def test_event_log_rejects_bad_transitions(self) -> None:
        """Invalid time, payload, or event names cannot enter the log."""
        log = EventLog()
        log.record(
            talk_id="talk",
            event="model_read",
            source_ms=100,
            wall_ms=200,
        )
        with self.assertRaisesRegex(ValueError, "source_ms"):
            log.record(
                talk_id="talk",
                event="model_read",
                source_ms=99,
                wall_ms=201,
            )
        with self.assertRaisesRegex(ValueError, "PCM range"):
            log.record(
                talk_id="talk",
                event="pcm_ready",
                source_ms=100,
                wall_ms=201,
            )
        with self.assertRaisesRegex(ValueError, "non-empty text"):
            log.record(
                talk_id="talk",
                event="text_committed",
                source_ms=100,
                wall_ms=201,
                text="",
            )


if __name__ == "__main__":
    unittest.main()
