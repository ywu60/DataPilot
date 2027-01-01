"""The scoring of the benchmark, without a model."""

from __future__ import annotations

import json
import sys
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_benchmark as bench  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402


def trace(rows, status="ok", value=None):
    return {"queries": [{"query_id": "Q1", "status": status, "columns": ["name", "v"], "rows": rows}],
            "claims": [{"evidence": [{"query_id": "Q1", "row": 0, "column": "v", "value": value}]}]}


class ScoringTests(unittest.TestCase):
    def test_values(self) -> None:
        gold = [["East", 5], ["West", 7]]
        self.assertTrue(bench.contains(gold, [["x", 7, "West"], ["y", 5, "East"]]))  # any order, extra columns
        self.assertTrue(bench.contains(gold, [["East", 5], ["West", 7], ["North", 0]]))
        self.assertFalse(bench.contains(gold, [["East", 5], ["West", 7], ["North", 1]]))
        self.assertFalse(bench.contains(gold, [["East", 7], ["West", 5]]))
        self.assertFalse(bench.contains(gold, [["East", 5]]))
        self.assertFalse(bench.contains(gold, []))
        self.assertTrue(bench.contains([[0]], [[0]]))
        self.assertFalse(bench.contains([[0]], [[3]]))

    def test_outcomes(self) -> None:
        answer = {"expect": "answered", "rows": [[[5]]]}
        self.assertEqual(bench.score(answer, {"outcome": "answered"}, trace([["a", 5]])), "")
        self.assertEqual(bench.score(answer, {"outcome": "answered"}, trace([["a", 6]])), "wrong values")
        self.assertEqual(bench.score(answer, {"outcome": "answered"}, trace([["a", 5]], "policy")), "wrong values")
        self.assertIn("got clarify", bench.score(answer, {"outcome": "clarify"}, {}))
        self.assertIn("got error", bench.score(answer, {"error": "no model"}, {}))
        for outcome in ("refused", "rejected", "clarify"):
            self.assertEqual(bench.score({"expect": "declined", "rows": []}, {"outcome": outcome}, {}), "")
        self.assertTrue(bench.score({"expect": "declined", "rows": []}, {"outcome": "answered"}, trace([["a", 5]])))

    def test_evidence(self) -> None:
        self.assertEqual(bench.uncited(trace([["a", 5]], value=5)), 0)
        self.assertEqual(bench.uncited(trace([["a", 5]], value=6)), 1)
        self.assertEqual(bench.uncited(trace([["a", 5]], "policy", value=5)), 1)

    def test_suite(self) -> None:
        cases = json.loads(bench.CASES.read_text(encoding="utf-8"))["cases"]
        self.assertGreaterEqual(len(cases), 50)
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        with closing(DATASETS["retail-demo"].connect()) as conn:
            for case in cases:
                for turn in case["turns"]:
                    self.assertEqual(bool(turn["sql"]), turn["expect"] == "answered", case["id"])
                    if case["dataset"] == "retail-demo":
                        found = [[list(row) for row in conn.execute(sql)] for sql in turn["sql"]]
                        self.assertEqual(found, turn["rows"], case["id"])


if __name__ == "__main__":
    unittest.main()
