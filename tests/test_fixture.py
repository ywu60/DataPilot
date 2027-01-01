"""Tests for the retail fixture, reference cases and runner script."""

from __future__ import annotations

import contextlib
import dataclasses
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.data import fixture, reference  # noqa: E402

Q3 = ("2025-07-01", "2025-10-01")
Q4 = ("2025-10-01", "2026-01-01")


def totals_from_rows(period, key):
    """Recompute gross sales from the raw rows without SQL."""
    start, end = period
    customers = {row[0]: row for row in fixture.ROWS["customers"]}
    products = {row[0]: row for row in fixture.ROWS["products"]}
    orders = {row[0]: row for row in fixture.ROWS["orders"]}
    totals = {}
    for order_id, _, product_id, quantity, price in fixture.ROWS["order_items"]:
        _, customer_id, order_date = orders[order_id]
        if start <= order_date < end:
            group = key(customers[customer_id], products[product_id])
            totals[group] = totals.get(group, 0) + quantity * price
    return totals


class FixtureTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = fixture.build_fixture()
        self.addCleanup(self.conn.close)

    def rows(self, case_id):
        return reference.run_case(self.conn, case_id)["actual"]


class FixtureTests(FixtureTestCase):
    def test_repeat_builds_are_identical(self):
        with contextlib.closing(fixture.build_fixture()) as other:
            self.assertEqual(fixture.normalized_rows(self.conn), fixture.normalized_rows(other))
            self.assertEqual(reference.build_report(self.conn), reference.build_report(other))

    def test_database_holds_exactly_the_declared_rows(self):
        declared = {t: [list(r) for r in rows] for t, rows in fixture.ROWS.items()}
        self.assertEqual(fixture.normalized_rows(self.conn), declared)

    def test_manifest_describes_keys_relationships_and_metric(self):
        manifest = fixture.schema_manifest(self.conn)
        items = manifest["tables"]["order_items"]
        self.assertEqual(items["primary_key"], ["order_id", "line_number"])
        self.assertEqual(
            items["foreign_keys"],
            [
                {"column": "order_id", "references": "orders.order_id"},
                {"column": "product_id", "references": "products.product_id"},
            ],
        )
        self.assertEqual(items["row_count"], 13)
        self.assertEqual(manifest["metrics"]["gross_sales"]["unit"], "USD cents (integer)")

    def test_data_dictionary_mentions_every_column(self):
        text = (ROOT / "docs" / "DATA_DICTIONARY.md").read_text(encoding="utf-8")
        for table, details in fixture.schema_manifest(self.conn)["tables"].items():
            for column in details["columns"]:
                self.assertIn(f"| `{table}` | `{column['name']}` |", text)

    def test_connection_rejects_writes(self):
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
            self.conn.execute("DELETE FROM order_items")

    def test_database_has_no_file(self):
        databases = self.conn.execute("PRAGMA database_list").fetchall()
        self.assertEqual([tuple(row[1:]) for row in databases], [("main", "")])

    def test_invalid_rows_are_rejected(self):
        bad_rows = {
            "impossible date": ("orders", (900, 1, "2025-02-30")),
            "unparseable date": ("orders", (900, 1, "last week")),
            "unknown customer": ("orders", (900, 99, "2025-07-01")),
            "fractional cents": ("order_items", (101, 9, 1, 1, 4.5)),
            "zero quantity": ("order_items", (101, 9, 1, 0, 500)),
        }
        for label, (table, row) in bad_rows.items():
            rows = {**fixture.ROWS, table: (*fixture.ROWS[table], row)}
            with self.subTest(label), mock.patch.object(fixture, "ROWS", rows):
                with self.assertRaises(sqlite3.IntegrityError):
                    fixture.build_fixture()


class ReferenceCaseTests(FixtureTestCase):
    def test_every_case_matches_its_hand_derived_answer(self):
        self.assertGreaterEqual(len(reference.REFERENCE_CASES), 6)
        for case_id in reference.REFERENCE_CASES:
            with self.subTest(case_id):
                result = reference.run_case(self.conn, case_id)
                self.assertEqual(result["actual"], result["expected"])
                self.assertTrue(result["passed"])

    def test_answers_agree_with_a_calculation_that_uses_no_sql(self):
        overall = {row[0]: row[2] for row in self.rows("RQ-01")}
        self.assertEqual(totals_from_rows(Q3, lambda c, p: "2025-Q3")["2025-Q3"], overall["2025-Q3"])
        self.assertEqual(totals_from_rows(Q4, lambda c, p: "2025-Q4")["2025-Q4"], overall["2025-Q4"])
        for case_id, key in (("RQ-02", lambda c, p: c[2]), ("RQ-03", lambda c, p: p[1])):
            prior, current = totals_from_rows(Q3, key), totals_from_rows(Q4, key)
            for name, prior_cents, current_cents in self.rows(case_id):
                with self.subTest(case=case_id, name=name):
                    self.assertEqual(prior_cents, prior.get(name, 0))
                    self.assertEqual(current_cents, current.get(name, 0))
        joined = {(row[0], row[1]): row[2] for row in self.rows("RQ-07")}
        self.assertEqual(joined, totals_from_rows(Q4, lambda c, p: (c[2], p[2])))

    def test_grouped_totals_and_changes_reconcile_with_overall(self):
        overall = self.rows("RQ-04")[0]
        quarterly = [row[2] for row in self.rows("RQ-01")]
        self.assertEqual(quarterly, overall[:2])
        for case_id in ("RQ-02", "RQ-03"):
            rows = self.rows(case_id)
            self.assertEqual([sum(r[1] for r in rows), sum(r[2] for r in rows)], quarterly)
        for case_id in ("RQ-05", "RQ-06"):
            changes = [row[3] for row in self.rows(case_id)]
            self.assertEqual(sum(changes), overall[2])
            self.assertTrue(max(changes) > 0 > min(changes))
        self.assertEqual(sum(row[2] for row in self.rows("RQ-07")), quarterly[1])

    def test_quarter_boundaries(self):
        # Removing a boundary-day order changes only the quarter it belongs to.
        sales_by_order = {100: (0, 0), 101: (13000, 0), 103: (12000, 0),
                          105: (0, 29000), 107: (0, 5300), 109: (0, 0)}
        for order_id, (q3_loss, q4_loss) in sales_by_order.items():
            rows = {t: tuple(r for r in table if t not in ("orders", "order_items") or r[0] != order_id)
                    for t, table in fixture.ROWS.items()}
            with self.subTest(order_id), mock.patch.object(fixture, "ROWS", rows):
                with contextlib.closing(fixture.build_fixture()) as conn:
                    actual = [r[2] for r in reference.run_case(conn, "RQ-01")["actual"]]
                self.assertEqual(actual, [45000 - q3_loss, 48200 - q4_loss])

    def test_fixture_detects_wrong_boundary_operators(self):
        for case_id in ("RQ-01", "RQ-02", "RQ-03", "RQ-04", "RQ-05", "RQ-06", "RQ-07"):
            case = reference.REFERENCE_CASES[case_id]
            for right, wrong in ((".order_date < ", ".order_date <= "), (".order_date >= ", ".order_date > ")):
                self.assertIn(right, case.sql)
                mutant = dataclasses.replace(case, sql=case.sql.replace(right, wrong))
                with self.subTest(case=case_id, operator=wrong):
                    self.assertFalse(reference._evaluate(self.conn, mutant)["passed"])

    def test_zero_denominator_gives_null_and_no_sales_gives_zero(self):
        regions = {row[0]: row[1:] for row in self.rows("RQ-05")}
        self.assertEqual(regions["East"], [0, 5300, 5300, None])
        self.assertEqual(regions["Central"], [0, 0, 0, None])
        self.assertEqual(self.rows("RQ-08"), [[0, 0]])

    def test_mismatches_are_reported(self):
        case = reference.REFERENCE_CASES["RQ-04"]
        wrong = {
            "value": {"expected": ((45000, 48200, 3201, 711),)},
            "type": {"expected": ((45000.0, 48200, 3200, 711),)},
            "columns": {"columns": ("a", "b", "c", "d")},
        }
        for label, change in wrong.items():
            with self.subTest(label):
                result = reference._evaluate(self.conn, dataclasses.replace(case, **change))
                self.assertFalse(result["passed"])


class InterfaceTests(FixtureTestCase):
    def test_sql_text_and_unknown_ids_are_refused_without_execution(self):
        statements = []
        self.conn.set_trace_callback(statements.append)
        for text in ("SELECT 1", "RQ-01; DROP TABLE orders", "RQ-99", ""):
            with self.subTest(text), self.assertRaises(reference.UnknownCaseError):
                reference.run_case(self.conn, text)
        self.assertEqual(statements, [])

    def test_case_registry_is_immutable(self):
        with self.assertRaises(TypeError):
            reference.REFERENCE_CASES["X"] = None
        with self.assertRaises(dataclasses.FrozenInstanceError):
            reference.REFERENCE_CASES["RQ-01"].sql = "SELECT 1"


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("run_fixture", ROOT / "scripts" / "run_fixture.py")
        cls.script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.script)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "out"

    def run_script(self):
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            return self.script.run(self.output), stdout.getvalue()

    def test_success_writes_artifacts_and_returns_zero(self):
        code, _ = self.run_script()
        self.assertEqual(code, 0)
        self.assertEqual(
            sorted(p.name for p in self.output.iterdir()),
            ["reference_results.json", "schema_manifest.json"],
        )
        report = json.loads((self.output / "reference_results.json").read_text())
        self.assertEqual(report["summary"], {"total": 8, "passed": 8, "failed": 0})

    def test_mismatch_returns_one_and_is_saved(self):
        wrong = dataclasses.replace(reference.REFERENCE_CASES["RQ-08"], expected=((1, 1),))
        cases = {**reference.REFERENCE_CASES, "RQ-08": wrong}
        with mock.patch.object(reference, "REFERENCE_CASES", cases):
            code, output = self.run_script()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  RQ-08", output)
        report = json.loads((self.output / "reference_results.json").read_text())
        self.assertEqual(report["summary"]["failed"], 1)

    def test_command_line_accepts_no_sql(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "run_fixture.py"), "SELECT 1"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("unrecognized arguments", result.stderr)

    def test_separate_processes_agree_and_use_no_network_or_subprocess(self):
        program = (
            "import sys\n"
            "def audit(event, args):\n"
            "    if event.startswith(('socket.', 'subprocess.', 'os.system', 'os.exec')):\n"
            "        raise RuntimeError('forbidden: ' + event)\n"
            "sys.addaudithook(audit)\n"
            "import runpy\n"
            "from pathlib import Path\n"
            "sys.exit(runpy.run_path(sys.argv[1])['run'](Path(sys.argv[2])))\n"
        )
        saved = []
        for seed in ("1", "2"):
            output = self.output / seed
            result = subprocess.run(
                [sys.executable, "-c", program, str(ROOT / "scripts" / "run_fixture.py"), str(output)],
                capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": seed},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            saved.append({p.name: p.read_bytes() for p in output.iterdir()})
        self.assertEqual(saved[0], saved[1])


if __name__ == "__main__":
    unittest.main()
