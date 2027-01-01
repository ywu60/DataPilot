"""Evaluation suites are untrusted: validation and guarded references (R01-001)."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_gateway import FORBIDDEN  # noqa: E402

import stand_in  # noqa: E402, F401
from datapilot import evaluation  # noqa: E402
from datapilot.__main__ import main  # noqa: E402
from datapilot.data.demo import build_demo  # noqa: E402
from datapilot.evaluation import SuiteError, evaluate, load_cases, run_references  # noqa: E402
from datapilot.gateway import Limits  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402

BUNDLED = ROOT / "eval" / "cases.json"
SECRET = "dummy-private-value"
GOOD = {"id": "T1", "split": "dev", "category": "total", "question": "How many orders were there?",
        "expect": "answered", "gold_sql": ["SELECT COUNT(*) AS n FROM orders"], "ordered": False}


class UnusedPlanner:
    name = "must-not-run"

    def plan(self, *args):
        raise AssertionError("the planner was called for an invalid suite")

    def usage(self):
        raise AssertionError("the planner was called for an invalid suite")


class SuiteTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def command(self, suite):
        """Run the CLI on a suite; return exit code, all output and whether results exist."""
        path, output = self.folder / "cases.json", self.folder / "out"
        path.write_bytes(suite if isinstance(suite, bytes) else json.dumps(suite).encode())
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            with mock.patch("datapilot.__main__._planner", return_value=UnusedPlanner()):
                code = main(["evaluate", "--planner", "offline", "--cases", str(path), "--output", str(output)])
        return code, text.getvalue(), output.exists()

    def suite(self, *cases, **changes):
        return {"version": "t", "dataset_id": "retail-demo", "dataset_version": "1.0.0",
                "cases": list(cases), **changes}

    def assert_rejected_everywhere(self, case, category, case_id="T1"):
        # A valid case first shows that nothing is scored before the bad one is found.
        cases = [{**GOOD, "id": "T0"}, case]
        with self.assertRaises(SuiteError) as caught:
            evaluate(cases, "retail-demo", UnusedPlanner(), "agent")
        self.assertEqual((caught.exception.category, caught.exception.case_id), (category, case_id))
        code, text, wrote = self.command(self.suite(*cases))
        self.assertEqual((code, wrote), (2, False), text)
        self.assertIn(f"({category})", text)
        self.assertNotIn("succeeded", text)
        self.assertNotIn("Traceback", text)
        return text


class GuardedReferenceTests(SuiteTestCase):
    def test_forbidden_reference_sql_is_rejected_by_every_route(self):
        for label, sql in FORBIDDEN.items():
            if not sql or len(sql) > 10_000:
                continue  # rejected earlier, as a format error; see the validation tests
            with self.subTest(label):
                self.assert_rejected_everywhere({**GOOD, "gold_sql": [sql]}, "policy")

    def test_external_files_are_not_read_created_or_changed(self):
        outside, missing = self.folder / "outside.db", self.folder / "missing.db"
        with contextlib.closing(sqlite3.connect(outside)) as conn, conn:
            conn.execute("CREATE TABLE private (value TEXT)")
            conn.execute("INSERT INTO private VALUES (?)", (SECRET,))
        before = outside.read_bytes()
        for sql in (
            f"ATTACH DATABASE '{outside}' AS x",
            f"ATTACH DATABASE '{missing}' AS x",
            f"/* SELECT */ ATTACH '{outside}' AS x",
            f"SELECT 1 AS n; ATTACH '{missing}' AS x",
            "DETACH DATABASE main",
            f"VACUUM INTO '{missing}'",
            "SELECT value AS n FROM x.private",
            f"SELECT readfile('{outside}') AS n",
            f"SELECT load_extension('{outside}') AS n",
        ):
            # Two references: the second could only succeed if the first had attached the file.
            case = {**GOOD, "gold_sql": [sql, "SELECT value AS n FROM x.private"]}
            with self.subTest(sql):
                with self.assertRaises(SuiteError):
                    run_references([case], "retail-demo")
                code, text, wrote = self.command(self.suite(case))
                self.assertEqual((code, wrote), (2, False))
                self.assertNotIn(SECRET, text)
        self.assertEqual(outside.read_bytes(), before)
        self.assertFalse(missing.exists())

    def test_invalid_sql_is_reported_with_its_case(self):
        text = self.assert_rejected_everywhere({**GOOD, "gold_sql": ["SELECT nope AS n FROM orders"]}, "sql")
        self.assertIn("case T1", text)

    def test_truncated_and_slow_references_invalidate_the_run(self):
        self.assert_rejected_everywhere({**GOOD, "gold_sql": ["SELECT order_id FROM orders"]}, "limit")
        heavy = {**GOOD, "gold_sql": ["SELECT COUNT(*) AS n FROM order_items a, order_items b"]}
        with self.assertRaises(SuiteError) as caught:
            evaluate([heavy], "retail-demo", UnusedPlanner(), "agent", Limits(max_steps=100_000))
        self.assertEqual(caught.exception.category, "limit")

    def test_wide_references_are_refused(self):
        self.assert_rejected_everywhere(
            {**GOOD, "gold_sql": ["SELECT 1 AS a, 2 AS b, 3 AS c, 4 AS d, 5 AS e"]}, "result")

    def test_error_text_is_short_and_printable(self):
        error = SuiteError("sql", "\x1b[2J" + "x" * 5000, "T1")
        self.assertTrue(str(error).isprintable())
        self.assertLess(len(str(error)), 300)


class ValidationTests(SuiteTestCase):
    def test_malformed_cases(self):
        bad = {
            "split": {"split": "test"}, "split type": {"split": ["dev"]}, "expect": {"expect": "maybe"},
            "expect type": {"expect": {}}, "ordered number": {"ordered": 1}, "ordered text": {"ordered": "no"},
            "empty question": {"question": " "}, "long question": {"question": "x" * 1001},
            "question type": {"question": 5}, "category": {"category": None},
            "sql text": {"gold_sql": "SELECT 1"}, "sql item": {"gold_sql": [1]}, "sql empty": {"gold_sql": [""]},
            "sql too long": {"gold_sql": ["SELECT 1 -- " + "x" * 10_000]},
            "too many": {"gold_sql": ["SELECT 1 AS n"] * 6}, "answered without sql": {"gold_sql": []},
            "declined with sql": {"expect": "refused"}, "extra field": {"params": {}},
        }
        for label, change in bad.items():
            with self.subTest(label):
                self.assert_rejected_everywhere({**GOOD, **change}, "format")
        for field in GOOD:
            if field != "id":
                with self.subTest(missing=field):
                    self.assert_rejected_everywhere({k: v for k, v in GOOD.items() if k != field}, "format")
        with self.subTest("duplicate id"):
            self.assert_rejected_everywhere({**GOOD, "id": "T0"}, "format", "T0")
        for case in ("text", None, [], {}, {**GOOD, "id": 7}, {**GOOD, "id": ""}):
            with self.subTest(case=case):
                self.assert_rejected_everywhere(case, "format", None)

    def test_malformed_suites(self):
        bad = {
            "not json": b"{", "not text": b"\xff\xfe\x00", "deeply nested": b"[" * 200_000,
            "a list": [], "no cases": self.suite(), "cases type": self.suite(cases={}),
            "too many cases": self.suite(*({**GOOD, "id": str(i)} for i in range(201))),
            "dataset": self.suite(GOOD, dataset_id="other"), "dataset type": self.suite(GOOD, dataset_id=[]),
            "dataset version": self.suite(GOOD, dataset_version="9"), "version": self.suite(GOOD, version=1),
            "too large": b" " * 1_000_001, "missing split": self.suite({**GOOD, "split": "holdout"}),
        }
        for label, suite in bad.items():
            with self.subTest(label):
                code, text, wrote = self.command(suite)
                self.assertEqual((code, wrote), (2, False), text)
                self.assertIn("invalid evaluation suite (format)", text)

    def test_direct_calls_are_validated(self):
        for cases, dataset in ((None, "retail-demo"), ([], "retail-demo"), ([GOOD], "other"), ([GOOD], None)):
            with self.subTest(cases=cases, dataset=dataset), self.assertRaises(SuiteError):
                evaluate(cases, dataset, UnusedPlanner(), "agent")
        with self.assertRaisesRegex(ValueError, "mode"):
            evaluate([GOOD], "retail-demo", UnusedPlanner(), "turbo")


class LegitimateSuiteTests(SuiteTestCase):
    def test_all_bundled_references_run_and_agree_with_unguarded_execution(self):
        total = 0
        with contextlib.closing(build_demo()) as trusted:
            for split in ("dev", "holdout"):
                info, cases = load_cases(BUNDLED, split)
                results = run_references(cases, info["dataset_id"])
                self.assertEqual(len(results), len(cases))
                for case in cases:
                    for sql, data in zip(case["gold_sql"], results[case["id"]], strict=True):
                        self.assertEqual(list(data.rows), trusted.execute(sql).fetchall())
                        total += 1
        self.assertEqual(total, 35)

    def test_custom_suite_still_works(self):
        case = {**GOOD, "question": "How many orders were placed in 2025?",
                "gold_sql": ["SELECT COUNT(*) AS n FROM orders WHERE order_date >= '2025-01-01'"]}
        records, summary = evaluate([case], "retail-demo", OfflinePlanner(), "agent")
        self.assertEqual((summary["cases"], summary["succeeded"], records[0]["failure"]), (1, 1, ""))

    def test_every_connection_for_references_is_guarded(self):
        with mock.patch.object(evaluation, "QueryGateway", side_effect=RuntimeError("guarded")):
            with self.assertRaisesRegex(RuntimeError, "guarded"):
                evaluate([GOOD], "retail-demo", UnusedPlanner(), "agent")


if __name__ == "__main__":
    unittest.main()
