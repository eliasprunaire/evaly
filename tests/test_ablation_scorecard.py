"""Tests unitaires pour tools/ablation_scorecard.py"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

from tools import ablation_scorecard as asc


def _make_runs(
    scores: list[float],
    *,
    opened: list[str] | None = None,
    reg: bool = False,
    blinded: bool = True,
    leaked: bool = True,
) -> list[dict[str, object]]:
    return [
        {
            "score": s,
            "opened_files": opened or [],
            "critical_regression": reg,
            "blinded_artifacts_only": blinded,
            "transcript_leak_audited": leaked,
        }
        for s in scores
    ]


class AblationScorecardTests(unittest.TestCase):
    def test_keep_larger_when_median_beats_smaller_by_threshold(self) -> None:
        payload = {
            "min_median_delta": 2.0,
            "min_replicates": 3,
            "arms": {
                "A_full": {
                    "bytes": 18000,
                    "declared_docs": ["AGENTS.md", "skills/a/SKILL.md", "docs/unused.md"],
                    "runs": _make_runs([9.0, 9.5, 8.5], opened=["AGENTS.md", "skills/a/SKILL.md"]),
                },
                "B_domain_only": {
                    "bytes": 6000,
                    "declared_docs": ["AGENTS.md"],
                    "runs": _make_runs([6.5, 6.0, 7.0], opened=["AGENTS.md"]),
                },
                "C_minimal_root": {
                    "bytes": 1500,
                    "declared_docs": ["AGENTS.md"],
                    "runs": _make_runs([5.0, 5.5, 6.0], opened=["AGENTS.md"]),
                },
            },
        }
        res = asc.evaluate_scorecard(payload)
        self.assertEqual("KEEP_LARGER", res["verdict"])
        self.assertEqual(["docs/unused.md"], res["never_opened_docs"])

    def test_prune_to_minimal_when_gain_below_threshold(self) -> None:
        payload = {
            "min_median_delta": 2.0,
            "min_replicates": 3,
            "arms": {
                "A_full": {
                    "bytes": 18000,
                    "declared_docs": ["AGENTS.md"],
                    "runs": _make_runs([7.5, 7.0, 8.0], opened=["AGENTS.md"]),
                },
                "B_domain_only": {
                    "bytes": 6000,
                    "declared_docs": ["AGENTS.md"],
                    "runs": _make_runs([7.0, 7.5, 7.0], opened=["AGENTS.md"]),
                },
                "C_minimal_root": {
                    "bytes": 1500,
                    "declared_docs": ["AGENTS.md"],
                    "runs": _make_runs([7.0, 7.0, 7.5], opened=["AGENTS.md"]),
                },
            },
        }
        res = asc.evaluate_scorecard(payload)
        self.assertEqual("PRUNE_TO_MINIMAL", res["verdict"])

    def test_inconclusive_when_replicates_or_blinding_missing(self) -> None:
        payload = {
            "min_median_delta": 2.0,
            "min_replicates": 3,
            "arms": {
                "A_full": {"bytes": 18000, "declared_docs": [], "runs": _make_runs([9.0, 9.5], blinded=False)},
                "B_domain_only": {"bytes": 6000, "declared_docs": [], "runs": _make_runs([6.0, 6.0, 6.0])},
                "C_minimal_root": {"bytes": 1500, "declared_docs": [], "runs": _make_runs([5.0, 5.0, 5.0])},
            },
        }
        with tempfile.TemporaryDirectory() as td:
            scorecard_file = Path(td) / "scorecard.json"
            scorecard_file.write_text(json.dumps(payload), encoding="utf-8")
            before = scorecard_file.stat().st_mtime_ns
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = asc.main([str(scorecard_file), "--json"])
            self.assertEqual(0, rc)
            res = json.loads(buf.getvalue())
            self.assertEqual("INCONCLUSIVE", res["verdict"])
            self.assertEqual(before, scorecard_file.stat().st_mtime_ns)


if __name__ == "__main__":
    unittest.main()
