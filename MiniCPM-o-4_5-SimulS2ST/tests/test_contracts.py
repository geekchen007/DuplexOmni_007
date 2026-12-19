"""Offline checks for the proposed reproduction contracts."""

import json
import tomllib
import unittest
from pathlib import Path

from data.release import release_times
from evaluation.penalty import sentence_scores

ROOT = Path(__file__).resolve().parents[1]
with (ROOT / "configs/reproduction.toml").open("rb") as stream:
    CONFIG = tomllib.load(stream)


class ContractTests(unittest.TestCase):
    """Check the shared experiment settings and boundary cases."""

    def test_release(self) -> None:
        """A partial last chunk is padded to the next tick."""
        path = ROOT / "tests/fixtures/example.json"
        row = json.loads(path.read_text(encoding="utf-8"))
        ends = [phrase["evidence_end_ms"] for phrase in row["phrases"]]
        unit = CONFIG["data"]["unit_ms"]
        self.assertEqual(release_times(ends, 3900, unit), [2000, 4000])
        self.assertEqual(release_times([2000, 900, 2001], 3900, unit),
                         [2000, 2000, 3000])
        with self.assertRaises(ValueError):
            release_times([3901], 3900, unit)

    def test_missing(self) -> None:
        """Only confirmed omissions receive the penalty."""
        scores = sentence_scores([(2000, 0.8), None], CONFIG["evaluation"])
        self.assertEqual(scores, (6000, 0.4))
        with self.assertRaises(ValueError):
            sentence_scores([], CONFIG["evaluation"])

    def test_batch(self) -> None:
        """Use the effective trainer arguments."""
        train = CONFIG["training"]
        batch = train["world_size"] * train["micro_batch"]
        self.assertEqual(
            batch * train["gradient_accumulation_steps"], train["global_batch"]
        )
