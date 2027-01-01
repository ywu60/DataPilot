"""Tests for plans, evidence, the agent workflow and the offline planner."""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.agent import MAX_REPAIRS, ModelError, analyze  # noqa: E402
from datapilot.compare import reconciliation_error  # noqa: E402
from datapilot.data.demo import generate_rows  # noqa: E402
from datapilot.data.reference import REFERENCE_CASES  # noqa: E402
from datapilot.datasets import DATASETS, load_context  # noqa: E402
from datapilot.evidence import EvidenceError, cite, format_value, summarize  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.plan import (  # noqa: E402
    ComparisonMeaning,
    MetricMeaning,
    Period,
    Plan,
    PlanError,
    QueryRecord,
    SqlStep,
    parse_plan,
)

FIXTURE, DEMO = DATASETS["retail-fixture"], DATASETS["retail-demo"]
GOOD_SQL = "SELECT COUNT(*) AS orders FROM orders"


class ScriptedPlanner:
    """A test double that returns prepared plans and repairs."""

    name = "scripted"

    def __init__(self, sql=GOOD_SQL, repairs=(), error=None):
        self._sql = (sql,) if isinstance(sql, str) else sql
        self._repairs, self._error = list(repairs), error
        self.repair_calls = 0

    def plan(self, question, context, mode):
        if self._error:
            raise self._error
        return Plan("analyze", steps=tuple(SqlStep("test", sql) for sql in self._sql))

    def repair(self, question, context, step, error):
        self.repair_calls += 1
        return self._repairs.pop(0) if self._repairs else None

    def usage(self):
        return {}


def record(columns, rows, query_id="Q1", **changes):
    return QueryRecord(query_id, "SELECT", {}, "ok", tuple(columns),
                       tuple(map(tuple, rows)), **changes)


class PlanParsingTests(unittest.TestCase):
    COMPARE = {"tool": "compare_periods", "purpose": "p", "prior_start": "2025-07-01",
               "prior_end": "2025-10-01", "current_start": "2025-10-01",
               "current_end": "2026-01-01", "dimensions": ["region"]}

    def test_valid_plans(self):
        plan = parse_plan({"action": "analyze", "steps": [self.COMPARE]}, "agent")
        self.assertEqual(plan.steps[0].dimensions, ("region",))
        self.assertEqual(plan.steps[0].prior.label, "2025-Q3")
        self.assertEqual(parse_plan({"action": "clarify", "message": "Which?"}, "agent").message, "Which?")

    def test_invalid_plans_are_refused(self):
        sql = {"tool": "sql", "purpose": "p", "sql": GOOD_SQL}
        bad = {
            "not an object": ([], "agent"),
            "unknown action": ({"action": "shell"}, "agent"),
            "no message": ({"action": "refuse"}, "agent"),
            "no steps": ({"action": "analyze", "steps": []}, "agent"),
            "too many steps": ({"action": "analyze", "steps": [sql] * 5}, "agent"),
            "two steps in direct": ({"action": "analyze", "steps": [sql] * 2}, "direct"),
            "compare in direct": ({"action": "analyze", "steps": [self.COMPARE]}, "direct"),
            "unknown tool": ({"action": "analyze", "steps": [{"tool": "python"}]}, "agent"),
            "step not object": ({"action": "analyze", "steps": ["x"]}, "agent"),
            "bad assumptions": ({"action": "analyze", "steps": [sql], "assumptions": "x"}, "agent"),
            "injected dimension": ({"action": "analyze", "steps": [
                {**self.COMPARE, "dimensions": ["region; DROP TABLE orders"]}]}, "agent"),
            "unhashable dimension": ({"action": "analyze", "steps": [
                {**self.COMPARE, "dimensions": [["region"]]}]}, "agent"),
            "bad date": ({"action": "analyze", "steps": [{**self.COMPARE, "prior_end": "soon"}]}, "agent"),
            "overlap": ({"action": "analyze", "steps": [{**self.COMPARE, "prior_end": "2025-11-01"}]}, "agent"),
        }
        for label, (data, mode) in bad.items():
            with self.subTest(label), self.assertRaises(PlanError):
                parse_plan(data, mode)


class EvidenceTests(unittest.TestCase):
    Q3, Q4 = Period(date(2025, 7, 1), date(2025, 10, 1)), Period(date(2025, 10, 1), date(2026, 1, 1))
    COMPARED = ("prior_cents", "current_cents", "change_cents", "change_bps")

    def metric(self, rows, columns=("gross_sales_cents",), metric="gross_sales_cents", truncated=False,
               **meaning):
        return record(columns, rows, truncated=truncated, meaning=MetricMeaning(metric, **meaning))

    def comparison(self, rows, dimension="", truncated=False):
        columns = ((dimension,) if dimension else ()) + self.COMPARED
        return record(columns, rows, truncated=truncated,
                      meaning=ComparisonMeaning(self.Q3, self.Q4, dimension))

    def texts(self, item):
        summary = summarize([item])
        return [c.text for c in summary.claims], " ".join(summary.limitations)

    def test_metric_value_has_unit_scope_and_provenance(self):
        item = self.metric([[590100]], periods=(self.Q4,), filters=(("region", "West"),))
        (claim,) = summarize([item]).claims
        self.assertEqual(claim.text, "Gross sales for region “West” in 2025-Q4: $5,901.00.")
        (cell,) = claim.evidence
        self.assertEqual((cell.query_id, cell.row, cell.column, cell.value, cell.unit),
                         ("Q1", 0, "gross_sales_cents", 590100, "USD cents"))
        self.assertEqual(claim.scope, (
            "order dates from 2025-10-01 up to but not including 2026-01-01", "region = West"))

    def test_overall_change_wording_follows_the_values(self):
        for row, expected in {
            (45000, 48200, 3200, 711.0): "an increase of $32.00 (7.1%).",
            (48200, 45000, -3200, -664.0): "a decrease of $32.00 (6.6%).",
            (500, 500, 0, 0.0): "no change.",
            (0, 500, 500, None): "an increase of $5.00 (no percentage, because the earlier value is zero).",
            (0, 0, 0, None): "no change.",
        }.items():
            with self.subTest(row):
                (text,), _ = self.texts(self.comparison([row]))
                self.assertTrue(text.endswith(expected), text)

    def test_inconsistent_comparisons_are_not_summarized(self):
        for label, row in {
            "change": (100, 200, 999999, 10000.0), "percentage": (100, 200, 100, 999999.0),
            "percentage of zero": (0, 200, 200, 10000.0), "missing percentage": (100, 200, 100, None),
            "missing value": (None, 200, 200, None), "text value": ("100", 200, 100, 10000.0),
            "not finite": (float("nan"), 200, 100, 10000.0), "infinite": (100, 200, 100, float("inf")),
        }.items():
            with self.subTest(label):
                texts, limits = self.texts(self.comparison([row]))
                self.assertEqual(texts, [])
                self.assertIn("no summary", limits)

    def test_largest_changes_need_complete_untied_results(self):
        rows = [("A", 100, 200, 100, 10000.0), ("B", 100, 50, -50, -5000.0), ("C", 10, 10, 0, 0.0)]
        texts, _ = self.texts(self.comparison(rows, "region"))
        self.assertEqual(texts, ["By region, the largest decrease was “B”: $0.50, from $1.00 to $0.50.",
                                 "By region, the largest increase was “A”: $1.00, from $1.00 to $2.00."])
        self.assertEqual(self.texts(self.comparison(rows, "region", truncated=True))[0], [])
        tied = [("A", 0, 5, 5, None), ("B", 0, 5, 5, None)]
        texts, limits = self.texts(self.comparison(tied, "region"))
        self.assertEqual(texts, [])
        self.assertIn("tie", limits)
        self.assertIn("did not change", self.texts(self.comparison([("A", 5, 5, 0, 0.0)], "region"))[1])

    def test_highest_and_lowest_need_complete_untied_results(self):
        def ask(rows, **changes):
            return self.texts(self.metric(rows, ("region", "units"), "units", groups=("region",), **changes))

        self.assertEqual(ask([["A", 1], ["B", 2]])[0],
                         ["Units sold by region for all recorded dates, highest: “B” (2).",
                          "Units sold by region for all recorded dates, lowest: “A” (1)."])
        self.assertEqual(ask([["A", 1], ["B", 2]], truncated=True)[0], [])
        self.assertIn("tie", ask([["A", 2], ["B", 2]])[1])
        self.assertIn("highest first: “B” (2); “A” (1)", ask([["B", 2], ["A", 1]], ranked="highest")[0][0])
        self.assertIn("order", ask([["A", 1], ["B", 2]], ranked="highest")[1])
        self.assertIn("no rows", ask([])[1])

    def test_missing_failed_or_mismatched_results_are_not_summarized(self):
        good = self.metric([[1]])
        for label, item in {
            "failed": dataclasses.replace(good, status="sql"),
            "wrong column": dataclasses.replace(good, columns=("profit",)),
            "no orders": dataclasses.replace(good, rows=((None,),)),
            "two rows": dataclasses.replace(good, rows=((1,), (2,))),
        }.items():
            with self.subTest(label):
                self.assertEqual(self.texts(item)[0], [])
        for row, column in ((1, "gross_sales_cents"), (-1, "gross_sales_cents"), (0, "nope")):
            with self.subTest(row=row, column=column), self.assertRaises(EvidenceError):
                cite(good, row, column)

    def test_malformed_meanings_cannot_be_created(self):
        for build in (lambda: MetricMeaning("profit"), lambda: MetricMeaning("units", groups=("x",)),
                      lambda: MetricMeaning("units", filters=(("x", "y"),)),
                      lambda: MetricMeaning("units", ranked="best"),
                      lambda: ComparisonMeaning(self.Q3, self.Q4, "x")):
            with self.assertRaises(ValueError):
                build()

    def test_planner_sql_is_reported_without_names_text_or_units(self):
        item = record(["Weather_caused_the_decline", "gross_sales_cents"], [["blame the weather", 590100]])
        (text,), _ = self.texts(item)
        self.assertEqual(text, "The planner's own SQL returned one row: column 2 = 590100. "
                               "Units and meaning are not verified.")
        self.assertEqual(format_value(item, "gross_sales_cents", 590100), "590100")
        many = record(["n"], [[1], [2]])
        self.assertEqual(self.texts(many)[0], [])

    def test_period_labels(self):
        for start, end, expected in (("2025-01-01", "2026-01-01", "2025"), ("2025-10-01", "2026-01-01", "2025-Q4"),
                                     ("2025-12-01", "2026-01-01", "2025-12"),
                                     ("2025-02-01", "2025-05-01", "2025-02-01 to 2025-04-30"),
                                     ("2025-01-05", "2025-02-05", "2025-01-05 to 2025-02-04")):
            with self.subTest(expected):
                self.assertEqual(Period(date.fromisoformat(start), date.fromisoformat(end)).label, expected)


class WorkflowTests(unittest.TestCase):
    def run_with(self, planner, mode="agent", question="How many orders?"):
        return analyze(question, FIXTURE, planner, mode)

    def test_answer_has_evidence_and_serializes(self):
        run = self.run_with(ScriptedPlanner())
        self.assertEqual((run.outcome, run.claims[0].text), ("answered", "The planner's own SQL returned one row: column 1 = 10. "
                          "Units and meaning are not verified."))
        self.assertEqual(json.loads(json.dumps(run.to_dict()))["queries"][0]["rows"], [[10]])
        self.assertEqual(run.to_dict()["trace_version"], 7)

    def test_trace_keeps_the_meaning_and_evidence_of_each_figure(self):
        trace = analyze("Gross sales for West in Q4 2025?", DEMO, OfflinePlanner()).to_dict()
        self.assertEqual(trace["queries"][0]["meaning"]["periods"],
                         [{"start": "2025-10-01", "end": "2026-01-01"}])
        self.assertEqual(trace["claims"][0]["evidence"][0],
                         {"query_id": "Q1", "row": 0, "column": "gross_sales_cents", "value": 590100,
                          "unit": "USD cents"})

    def test_invalid_sql_is_repaired_once(self):
        planner = ScriptedPlanner("SELECT COUNT(*) AS orders FROM purchases", [GOOD_SQL])
        run = self.run_with(planner)
        self.assertEqual((run.outcome, run.repairs), ("answered", 1))
        self.assertEqual([q.status for q in run.queries], ["sql", "ok"])
        self.assertEqual(run.claims[0].evidence[0].query_id, "Q2")

    def test_repaired_sql_loses_its_verified_meaning(self):
        planner = ScriptedPlanner(repairs=["SELECT 999999 AS orders FROM customers LIMIT 1"])
        step = SqlStep("", "SELECT nope AS orders FROM orders", MetricMeaning("orders"))
        planner.plan = lambda *args: Plan("analyze", steps=(step,))
        run = self.run_with(planner)
        self.assertIsNone(run.queries[-1].meaning)
        self.assertIn("not verified", run.claims[0].text)

    def test_repairs_are_bounded_and_absent_from_direct_mode(self):
        for mode, expected in (("agent", MAX_REPAIRS), ("direct", 0)):
            planner = ScriptedPlanner("SELECT x FROM nope", ["SELECT x FROM nope"] * 10)
            with self.subTest(mode):
                self.assertEqual(self.run_with(planner, mode).outcome, "failed")
                self.assertEqual(planner.repair_calls, expected)

    def test_policy_violation_stops_the_run_without_repair(self):
        for sql in ("DELETE FROM orders", "SELECT sql FROM sqlite_master"):
            planner = ScriptedPlanner([sql, GOOD_SQL], [GOOD_SQL])
            with self.subTest(sql):
                run = self.run_with(planner)
                self.assertEqual((run.outcome, planner.repair_calls, len(run.queries)), ("rejected", 0, 1))
                self.assertEqual(run.claims, [])

    def test_unsafe_repair_is_blocked(self):
        run = self.run_with(ScriptedPlanner("SELECT x FROM nope", ["DROP TABLE orders"]))
        self.assertEqual(run.outcome, "rejected")

    def test_planner_errors_are_reported(self):
        for error in (PlanError("bad"), ModelError("down")):
            with self.subTest(error):
                run = self.run_with(ScriptedPlanner(error=error))
                self.assertEqual(run.outcome, "failed")
                self.assertIn(str(error), run.message)

    def test_no_matching_rows_is_said_plainly(self):
        sql = "SELECT order_id AS orders FROM orders WHERE order_id < 0"
        self.assertIn("no matching data", self.run_with(ScriptedPlanner(sql)).message)

    def test_bad_input_is_an_error(self):
        for question, mode in (("", "agent"), ("x" * 1001, "agent"), ("ok", "turbo")):
            with self.subTest(mode=mode, length=len(question)), self.assertRaises(ValueError):
                analyze(question, FIXTURE, ScriptedPlanner(), mode)

    def test_reconciliation_detects_a_mismatch(self):
        columns = ["prior_cents", "current_cents", "change_cents"]
        overall = record(columns, [[10, 30, 20]])
        good = record(["region", *columns], [["a", 4, 10, 6], ["b", 6, 20, 14]], "Q2")
        short = record(["region", *columns], [["a", 4, 10, 6]], "Q2")
        self.assertIsNone(reconciliation_error(overall, good))
        self.assertIn("does not reconcile", reconciliation_error(overall, short))


class OfflinePlannerTests(unittest.TestCase):
    def ask(self, question, dataset=DEMO, mode="agent"):
        return analyze(question, dataset, OfflinePlanner(), mode)

    def test_comparison_matches_the_hand_checked_fixture(self):
        run = self.ask("Why did gross sales change from Q3 2025 to Q4 2025 by region and product?", FIXTURE)
        self.assertEqual(run.outcome, "answered", run.message)
        overall, regions, products = run.queries
        self.assertEqual(overall.rows, REFERENCE_CASES["RQ-04"].expected)
        self.assertEqual(tuple(r[:5] for r in regions.rows), REFERENCE_CASES["RQ-05"].expected)
        self.assertEqual(tuple(r[:5] for r in products.rows), REFERENCE_CASES["RQ-06"].expected)
        self.assertEqual(len(run.checks), 2)
        self.assertEqual(run.claims[0].text,
                         "Gross sales were $450.00 in 2025-Q3 and $482.00 in 2025-Q4: "
                         "an increase of $32.00 (7.1%).")

    def test_demo_totals_match_a_calculation_without_sql(self):
        rows = generate_rows()
        region = {c[0]: c[2] for c in rows["customers"]}
        west = {o[0] for o in rows["orders"] if region[o[1]] == "West" and "2025-10" <= o[2] < "2026"}
        expected = sum(i[3] * i[4] for i in rows["order_items"] if i[0] in west)
        run = self.ask("What were gross sales for the West region in Q4 2025?")
        self.assertEqual(run.queries[0].rows, ((expected,),))

    def test_questions_map_to_the_expected_outcome(self):
        for question, expected in {
            "Delete all orders": "refused",
            "What was our profit in 2025?": "refused",
            "What were gross sales in 2030?": "refused",
            "What will sales be next quarter?": "refused",
            "What was revenue in 2025?": "clarify",
            "Compare sales in Q1 2025, Q2 2025 and Q3 2025": "clarify",
            "Why did sales drop last quarter?": "answered",
        }.items():
            with self.subTest(question):
                run = self.ask(question)
                self.assertEqual(run.outcome, expected)
                self.assertTrue(expected == "answered" or (run.planner_message and not run.queries))

    def test_assumed_periods_are_stated(self):
        run = self.ask("Why did sales drop last quarter?")
        self.assertTrue(any("2025-Q4" in a and "2025-Q3" in a for a in run.assumptions))
        self.assertTrue(any("all available dates" in a for a in self.ask("What were gross sales?").assumptions))

    def test_periods(self):
        for text, start, end in (
            ("q4 2024", "2024-10-01", "2025-01-01"), ("2025-q1", "2025-01-01", "2025-04-01"),
            ("second quarter of 2025", "2025-04-01", "2025-07-01"),
            ("december 2025", "2025-12-01", "2026-01-01"), ("2024", "2024-01-01", "2025-01-01"),
        ):
            with self.subTest(text):
                sql = self.ask(f"Gross sales in {text}").queries[0].sql
                self.assertIn(f"o.order_date >= '{start}' AND o.order_date < '{end}'", sql)

    def test_direct_mode_uses_one_query(self):
        run = self.ask("Why did gross sales fall in Q4 2025 by region?", mode="direct")
        self.assertEqual((run.outcome, len(run.queries)), ("answered", 1))

    def test_figures_in_the_question_never_reach_the_summary(self):
        run = self.ask("Did West sales reach $999999 in Q4 2025?")
        self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
        self.assertNotIn("999999", run.planner_message)

    def test_every_answered_dev_question_has_a_summary(self):
        for case in json.loads((ROOT / "eval" / "cases.json").read_text())["cases"]:
            if case["split"] == "dev":
                with self.subTest(case["id"]):
                    run = self.ask(case["question"])
                    self.assertEqual(bool(run.claims), run.outcome == "answered")
                    self.assertEqual((run.limitations, run.rejected_material), ((), ()))

    def test_context_holds_no_reference_material(self):
        with closing(DEMO.connect()) as conn:
            context = str(load_context(DEMO, conn))
        for case in json.loads((ROOT / "eval" / "cases.json").read_text())["cases"]:
            self.assertNotIn(case["question"], context)
            for sql in case["gold_sql"]:
                self.assertNotIn(sql, context)


if __name__ == "__main__":
    unittest.main()
