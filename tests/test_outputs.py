"""Tests for reports, scoring and the command line."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stand_in import without_model  # noqa: E402
from datapilot.__main__ import main  # noqa: E402
from datapilot.agent import Run, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.evaluation import evaluate, load_cases, matches  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.plan import QueryRecord  # noqa: E402
from datapilot.report import chart_svg, render_html, render_text  # noqa: E402

CASES = ROOT / "eval" / "cases.json"


def record(columns, rows, **changes):
    return QueryRecord("Q1", "SELECT", {}, "ok", tuple(columns), tuple(map(tuple, rows)), **changes)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.run_ = analyze("Why did gross sales fall in Q4 2025 by region?",
                            DATASETS["retail-demo"], OfflinePlanner())

    def test_both_formats_show_claims_figures_and_caution(self):
        for text in (render_text(self.run_), render_html(self.run_)):
            self.assertIn("the largest decrease was “West”: $12,161.10", text)
            self.assertIn("They do not show why", text)

    def test_html_is_well_formed_and_every_evidence_link_resolves(self):
        ids, links, stack = set(), [], []

        class Parser(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                ids.add(attrs.get("id"))
                if tag == "a":
                    links.append(attrs["href"][1:])
                if tag != "meta":
                    stack.append(tag)

            def handle_startendtag(self, tag, attrs):
                pass

            def handle_endtag(self, tag):
                assert stack.pop() == tag

        Parser().feed(render_html(self.run_))
        self.assertEqual(stack, [])
        self.assertTrue(links)
        self.assertLessEqual(set(links), ids)

    def test_untrusted_text_is_escaped(self):
        attack = "<script>alert(1)</script>"
        run = Run("id", attack, "d", "1", attack, "agent", "refused", attack, attack, (attack,),
                  [record([attack, "n"], [[attack, 1], ["b", 2]], note=attack)],
                  limitations=(attack,))
        self.assertNotIn("<script", render_html(run))
        run.message = "\x1b[2Jwiped"
        self.assertNotIn("\x1b", render_text(run))

    def test_chart_only_when_suitable(self):
        self.assertIn("<svg", chart_svg(record(["region", "n"], [["a", 1], ["b", -2]])))
        self.assertIn("<svg", chart_svg(record(["region", "n"], [["a", 0], ["b", None]])))
        unsuitable = {
            "one row": record(["region", "n"], [["a", 1]]),
            "no labels": record(["n", "m"], [[1, 2], [3, 4]]),
            "no numbers": record(["a", "b"], [["x", "y"], ["z", "w"]]),
            "truncated": record(["region", "n"], [["a", 1], ["b", 2]], truncated=True),
            "too many": record(["region", "n"], [[str(i), i] for i in range(30)]),
        }
        for label, value in unsuitable.items():
            with self.subTest(label):
                self.assertEqual(chart_svg(value), "")


class ScoringTests(unittest.TestCase):
    def test_matching_rules(self):
        gold = [("a", 1), ("b", 2)]
        for label, rows, ordered, expected in (
            ("same", [("a", 1), ("b", 2)], True, True),
            ("columns swapped, extra column", [(9, 1, "a"), (9, 2, "b")], False, True),
            ("reordered", [("b", 2), ("a", 1)], False, True),
            ("reordered but order matters", [("b", 2), ("a", 1)], True, False),
            ("wrong value", [("a", 1), ("b", 3)], False, False),
            ("values swapped", [("a", 2), ("b", 1)], False, False),
            ("missing row", [("a", 1)], False, False),
            ("extra row", [("a", 1), ("b", 2), ("c", 3)], False, False),
            ("too few columns", [("a",), ("b",)], False, False),
        ):
            with self.subTest(label):
                self.assertEqual(matches(gold, rows, ordered), expected)
        self.assertFalse(matches([(100,)], [(100.4,)], False))
        self.assertTrue(matches([(100.3,)], [(100,)], False))
        self.assertFalse(matches([(0,)], [(None,)], False))

    def test_suite_is_well_formed(self):
        cases = json.loads(CASES.read_text())["cases"]
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        self.assertEqual(len({c["question"] for c in cases}), len(cases))
        for case in cases:
            self.assertEqual(case["expect"] == "answered", bool(case["gold_sql"]), case["id"])

    def test_wrong_answers_are_scored_as_failures(self):
        info, cases = load_cases(CASES, "dev")
        changed = {**cases[0], "gold_sql": ["SELECT 1 AS v"]}
        declined = {**cases[1], "expect": "refused", "gold_sql": []}
        records, summary = evaluate([changed, declined], info["dataset_id"], OfflinePlanner(), "agent")
        self.assertEqual([r["failure"] for r in records],
                         ["wrong result", "expected refused, got answered"])
        self.assertEqual((summary["succeeded"], summary["cases"]), (0, 2))


class CommandLineTests(unittest.TestCase):
    def command(self, *args):
        with without_model(), contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(args)
        return code, out.getvalue(), err.getvalue()

    def test_ask_and_save(self):
        with tempfile.TemporaryDirectory() as folder:
            code, out, _ = self.command("ask", "Gross sales by region in 2025", "--save", folder)
            self.assertEqual((code, sorted(p.suffix for p in Path(folder).iterdir())), (0, [".csv", ".csv", ".html", ".json"]))
            self.assertIn("North", out)

    def test_evaluate_writes_both_configurations(self):
        with tempfile.TemporaryDirectory() as folder:
            code, _, _ = self.command("evaluate", "--cases", str(CASES), "--output", folder)
            summary = json.loads((Path(folder) / "dev-summary.json").read_text())
        self.assertEqual((code, [c["mode"] for c in summary["configurations"]]), (0, ["direct", "agent"]))

    def test_errors_are_short_messages(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, _, err = self.command("ask", "x", "--planner", "llm")
        self.assertEqual(code, 2)
        self.assertIn("DATAPILOT_BASE_URL", err)
        self.assertEqual(self.command("ask", " ")[0], 2)


if __name__ == "__main__":
    unittest.main()
