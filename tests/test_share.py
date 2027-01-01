"""Share of gross sales: arithmetic, scope, evidence and trust boundaries.

Expected figures are written out by hand, or added up in Python from raw rows.
They never come from the SQL under test.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from collections import Counter
from contextlib import closing
from datetime import date
from fractions import Fraction
from math import floor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_llm import FakeModel  # noqa: E402

from datapilot.agent import analyze  # noqa: E402
from datapilot.data.fixture import build_fixture  # noqa: E402
from datapilot.datasets import DATASETS, DIMENSIONS  # noqa: E402
from datapilot.evaluation import evaluate, load_cases, run_references  # noqa: E402
from datapilot.evidence import EvidenceError, check_shares, summarize  # noqa: E402
from datapilot.gateway import Limits, PolicyViolation, QueryGateway  # noqa: E402
from datapilot.llm import LlmPlanner  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.plan import (  # noqa: E402
    Period,
    Plan,
    PlanError,
    QueryRecord,
    ShareMeaning,
    ShareStep,
    SqlStep,
    parse_plan,
)
from datapilot.report import render_html, render_text  # noqa: E402
from datapilot.share import share_query  # noqa: E402

FIXTURE, DEMO = DATASETS["retail-fixture"], DATASETS["retail-demo"]
Q3 = Period(date(2025, 7, 1), date(2025, 10, 1))
Q4 = Period(date(2025, 10, 1), date(2026, 1, 1))
REGION_Q3 = ShareMeaning("region", Q3)
COLUMNS = ("region", "group_sales_cents", "total_sales_cents", "share_bps")
QUESTION = "What share of gross sales came from each region in Q3 2025?"


def changed(*statements):
    """The fixture with extra SQL applied, as a separate dataset. Nothing is saved."""

    def connect():
        conn = build_fixture()
        conn.execute("PRAGMA query_only = OFF")
        conn.execute("PRAGMA foreign_keys = OFF")
        for statement in statements:
            conn.execute(statement)
        conn.commit()
        conn.execute("PRAGMA query_only = ON")
        return conn

    return dataclasses.replace(FIXTURE, connect=connect)


def run_share(meaning, dataset=FIXTURE, limits=Limits()):
    class SharePlanner(OfflinePlanner):
        def plan(self, question, context, mode):
            return Plan("analyze", steps=(ShareStep("note", meaning),))

    return analyze("question", dataset, SharePlanner(), "agent", limits)


def ask(question, dataset=FIXTURE, mode="agent"):
    return analyze(question, dataset, OfflinePlanner(), mode)


def record(rows, columns=COLUMNS, **changes):
    return QueryRecord("Q1", "SELECT", {}, "ok", columns, tuple(map(tuple, rows)),
                       **{"meaning": REGION_Q3, **changes})


class ArithmeticTests(unittest.TestCase):
    def test_hand_calculated_q3(self):
        expected = {
            "region": [("South", 17000, 45000, 3778), ("North", 16000, 45000, 3556),
                       ("West", 12000, 45000, 2667), ("Central", 0, 45000, 0), ("East", 0, 45000, 0)],
            "product": [("Backpack", 20000, 45000, 4444), ("Desk Chair", 15000, 45000, 3333),
                        ("Notebook", 10000, 45000, 2222), ("Desk Lamp", 0, 45000, 0)],
            "category": [("Accessories", 20000, 45000, 4444), ("Furniture", 15000, 45000, 3333),
                         ("Stationery", 10000, 45000, 2222)],
        }
        for dimension, rows in expected.items():
            with self.subTest(dimension):
                run = run_share(ShareMeaning(dimension, Q3))
                self.assertEqual((run.outcome, list(run.queries[0].rows)), ("answered", rows))

    def test_matches_totals_added_up_from_raw_rows(self):
        periods = [None, Q3, Q4, Period(date(2024, 2, 1), date(2024, 3, 1)),
                   Period(date(2025, 9, 30), date(2025, 10, 1))]
        for dataset in (FIXTURE, DEMO):
            with closing(dataset.connect()) as conn:
                table = {name: conn.execute(f"SELECT * FROM {name}").fetchall()
                         for name in ("customers", "products", "orders", "order_items")}
            regions = {row[0]: row[2] for row in table["customers"]}
            products = {row[0]: row[1:] for row in table["products"]}
            orders = {row[0]: row[1:] for row in table["orders"]}
            for dimension in DIMENSIONS:
                for period in periods:
                    sums = Counter()
                    names = {"region": regions.values(), "product": (p[0] for p in products.values()),
                             "category": (p[1] for p in products.values())}[dimension]
                    sums.update(dict.fromkeys(names, 0))
                    for order_id, _, product_id, quantity, price in table["order_items"]:
                        customer_id, day = orders[order_id]
                        if period and not period.start <= date.fromisoformat(day) < period.end:
                            continue
                        name = {"region": regions[customer_id], "product": products[product_id][0],
                                "category": products[product_id][1]}[dimension]
                        sums[name] += quantity * price
                    total = sum(sums.values())
                    expected = {
                        (name, cents, total,
                         floor(Fraction(10000 * cents, total) + Fraction(1, 2)) if total else None)
                        for name, cents in sums.items()
                    }
                    with self.subTest(dataset.dataset_id, dimension=dimension, period=period):
                        run = run_share(ShareMeaning(dimension, period), dataset)
                        self.assertEqual(run.outcome, "answered")
                        self.assertEqual(set(run.queries[0].rows), expected)
                        self.assertEqual(len(run.queries[0].rows), len(expected))

    def test_half_a_basis_point_rounds_up(self):
        # 1 of 20,000 cents is exactly half a basis point.
        dataset = changed("DELETE FROM order_items",
                          "INSERT INTO order_items VALUES (101, 1, 1, 1, 1), (102, 1, 1, 1, 19999)")
        rows = {row[0]: row[3] for row in run_share(REGION_Q3, dataset).queries[0].rows}
        self.assertEqual((rows["North"], rows["South"]), (1, 10000))

    def test_rounding_is_disclosed_not_hidden(self):
        run = ask(QUESTION)
        self.assertEqual(sum(row[3] for row in run.queries[0].rows), 10001)
        self.assertEqual(run.limitations, (
            "Q1: because of rounding, the shares add up to 100.01% instead of 100%. "
            "The amounts add up exactly.",))
        self.assertEqual(ask("Share of sales by region in September 2025").limitations, ())

    def test_ties_are_listed_by_name_without_naming_a_winner(self):
        dataset = changed("DELETE FROM order_items",
                          "INSERT INTO order_items VALUES (101, 1, 1, 1, 50), (102, 1, 1, 1, 50)")
        claim = run_share(REGION_Q3, dataset).claims[0].text
        self.assertIn("“North” 50.00% ($0.50); “South” 50.00% ($0.50)", claim)


class NoResultTests(unittest.TestCase):
    def test_share_zero_total(self):
        """Case SHARE-ZERO: a period that the data covers but that has no sales."""
        dataset = dataclasses.replace(FIXTURE, first_date=date(2025, 4, 1))
        for mode in ("direct", "agent"):
            run = ask("What share of sales came from each region in May 2025?", dataset, mode)
            with self.subTest(mode):
                self.assertEqual(run.outcome, "answered")
                self.assertEqual({row[1:] for row in run.queries[0].rows}, {(0, 0, None)})
                self.assertEqual([c.text for c in run.claims], [
                    "There were no gross sales in 2025-05, so shares by region do not apply."])
                self.assertEqual([(c.column, c.value) for c in run.claims[0].evidence],
                                 [("total_sales_cents", 0)])
                text = render_text(run)
                self.assertIn("not applicable", text)
                self.assertNotIn("%", text.split("Q1  ")[1].replace("share %", ""))

    def test_free_items_only_also_have_no_share(self):
        dataset = changed("UPDATE order_items SET unit_price_cents = 0")
        self.assertIn("no gross sales", run_share(REGION_Q3, dataset).claims[0].text)

    def test_empty_tables(self):
        run = run_share(REGION_Q3, changed(*(f"DELETE FROM {t}" for t in (
            "order_items", "orders", "products", "customers"))))
        self.assertEqual((run.outcome, run.claims), ("answered", []))
        self.assertEqual(run.limitations, ("Q1: no summary, because it returned no rows.",))

    def test_sales_missing_from_the_groups_stop_the_answer(self):
        # An order whose customer does not exist is in the total but in no region.
        run = run_share(REGION_Q3, changed("UPDATE orders SET customer_id = 99 WHERE order_id = 101"))
        self.assertEqual((run.outcome, run.claims), ("failed", []))
        self.assertEqual(run.message, "Q1 cannot be used: the groups do not add up to the total.")

    def test_truncation_withholds_shares(self):
        run = run_share(REGION_Q3, limits=Limits(max_rows=3))
        self.assertTrue(run.queries[0].truncated)
        self.assertEqual((run.claims, run.checks), (
            [], ["Some results were cut to the row limit and may be incomplete."]))
        self.assertIn("no shares are stated", run.limitations[0])

    def test_limits_stop_the_answer(self):
        run = run_share(REGION_Q3, DEMO, Limits(max_steps=1000))
        self.assertEqual((run.outcome, run.queries[0].status, run.claims), ("failed", "limit", []))

    def test_inconsistent_results_are_never_summarized(self):
        good = [("a", 1, 3, 3333), ("b", 2, 3, 6667)]
        self.assertEqual(len(summarize([record(reversed(good))]).claims), 1)
        bad = {
            "groups do not add up": [("a", 1, 4, 2500), ("b", 2, 4, 5000)],
            "wrong percentage": [("b", 2, 3, 6666), ("a", 1, 3, 3333)],
            "different totals": [("b", 2, 3, 6667), ("a", 1, 4, 2500)],
            "missing percentage": [("b", 2, 3, None), ("a", 1, 3, 3333)],
            "percentage of zero": [("a", 0, 0, 0)],
            "negative": [("b", 4, 3, 13333), ("a", -1, 3, -3333)],
            "fraction": [("b", 2.0, 3, 6667), ("a", 1, 3, 3333)],
            "fractional percentage": [("b", 2, 3, 6667.0), ("a", 1, 3, 3333)],
            "missing amount": [("b", None, 3, None), ("a", 3, 3, 10000)],
            "wrong order": good,
        }
        for label, rows in bad.items():
            with self.subTest(label):
                self.assertEqual(summarize([record(rows)]).claims, ())
        for changes in ({"columns": ("product", *COLUMNS[1:])}, {"rows": ()}):
            with self.subTest(str(changes)), self.assertRaises(EvidenceError):
                check_shares(dataclasses.replace(record(good), **changes), REGION_Q3)


class QuestionTests(unittest.TestCase):
    def meaning(self, question, dataset=FIXTURE):
        run = ask(question, dataset)
        self.assertEqual(run.outcome, "answered", (question, run.planner_message))
        self.assertIsInstance(run.queries[0].meaning, ShareMeaning, question)
        return run.queries[0].meaning

    def test_paraphrases(self):
        september = Period(date(2025, 9, 1), date(2025, 10, 1))
        year = Period(date(2025, 1, 1), date(2026, 1, 1))
        for question, dimension, period in (
            (QUESTION, "region", Q3),
            ("Show sales share by product for Q4 2025", "product", Q4),
            ("What percentage of total sales did each category represent in 2025?", "category", year),
            ("For September 2025, what percent of sales came from every region?", "region", september),
            ("What fraction of our gross sales was each product's in 2025-Q3?", "product", Q3),
            ("What % of Q4 2025 sales did each product category account for?", "category", Q4),
            ("Please tell me the shares of sales by region, for all recorded dates.", "region", None),
            ("Each region’s share of all sales", "region", None),
            ("What share of sales did each region have last quarter?", "region", Q4),
            ("What proportion of sales do regions contribute in the fourth quarter of 2025?", "region", Q4),
        ):
            with self.subTest(question):
                self.assertEqual(self.meaning(question), ShareMeaning(dimension, period))

    def test_all_dates_is_a_stated_assumption(self):
        run = ask("Share of sales by region")
        self.assertIn("No period was given, so all available dates are included.", run.assumptions)
        self.assertIn("for all recorded dates", run.claims[0].text)
        self.assertEqual(run.queries[0].rows[0][2], 111700)

    def test_anything_that_might_change_the_total_is_asked_about(self):
        for question in (
            "What share of sales came from West in Q3 2025?",
            "What share of Furniture sales came from each region in Q3 2025?",
            "Share of sales by region excluding returns customers in 2025",
            "What share of sales came from each region except one in 2025?",
            "What share of online sales came from each region in 2025?",
            "What share of sales in the US came from each region in 2025?",
            "What share of sales came from my region in 2025?",
            "What share of sales over $100 came from each region in 2025?",
            "What share of weekend sales came from each product in 2025?",
            "What is the largest region's share of sales in 2025?",
            "What share of sales came from the top three products in 2025?",
            "What share of customers did each region account for in 2025?",
            "What share of orders came from each product in 2025?",
            "What share of net sales came from each region in 2025?",
            "What share came from each region in 2025?",
            "What share of sales came from each customer in 2025?",
            "What share of sales came from each month in 2025?",
            "What share of sales came from each region and product in 2025?",
            "What is each product's share of its category's sales in 2025?",
            "What is our share of sales in 2025?",
            "Share of sales by region in Q3 and Q4 2025",
            "Share of sales by region over time",
            "Share of sales by region and date",
            "Share of sales by region before Q4 2025",
            "Share of sales by region since Q3 2025",
            "Share of sales by region up to Q3 2025",
            "Share of sales by region as of Q3 2025",
            "Share of sales by region in the first half of 2025",
            "Share of sales by region on August 15 2025",
            "Share of sales by region in May",
            "Share of sales by region last month",
            "How did each region's share of sales change in Q4 2025?",
            "What share of the decline in sales came from each region in Q4 2025?",
            "What percentage did sales fall in Q4 2025?",
            "Share the sales by region in Q3 2025",
            "Can you share each region's sales in Q3 2025?",
        ):
            with self.subTest(question):
                run = ask(question)
                self.assertIn(run.outcome, ("clarify", "refused"), run.claims)
                self.assertEqual(run.queries, [])

    def test_the_reason_for_asking_is_named(self):
        for question, reason in (
            ("What share of sales came from West in 2025?", "limited to West."),
            ("What share of online sales came from each region?", "“online”"),
            ("What share of sales came from the top products?", "highest or lowest"),
            ("Share of sales by region in Q3 and Q4 2025", "single period"),
        ):
            with self.subTest(question):
                self.assertIn(reason, ask(question).planner_message)

    def test_changes_expressed_in_percent_still_work(self):
        run = ask("By what percent did sales rise from Q3 2025 to Q4 2025?")
        self.assertIn("an increase of $32.00 (7.1%)", run.claims[0].text)

    def test_unsafe_and_unrecorded_requests_are_refused(self):
        for question in ("Delete each region's share of sales", "What share of profit came from each region?",
                         "Share of sales by region in Q1 2030"):
            with self.subTest(question):
                run = ask(question)
                self.assertEqual((run.outcome, run.queries), ("refused", []))

    def test_both_modes_use_one_query_and_agree(self):
        direct, agent = (ask(QUESTION, mode=mode) for mode in ("direct", "agent"))
        self.assertEqual((len(direct.queries), len(agent.queries)), (1, 1))
        self.assertEqual(direct.queries[0].rows, agent.queries[0].rows)
        self.assertEqual(direct.claims, agent.claims)


class EvidenceTests(unittest.TestCase):
    def test_every_share_cites_its_amount_and_total(self):
        run = ask(QUESTION)
        (claim,) = run.claims
        self.assertEqual(claim.text, (
            "Share of gross sales by region in 2025-Q3, out of $450.00, largest first: "
            "“South” 37.78% ($170.00); “North” 35.56% ($160.00); “West” 26.67% ($120.00); "
            "“Central” 0.00% ($0.00); “East” 0.00% ($0.00)."))
        self.assertEqual(claim.scope, (
            "order dates from 2025-07-01 up to but not including 2025-10-01",
            "every region, without filters"))
        self.assertEqual([(c.row, c.column, c.value, c.unit) for c in claim.evidence[:4]], [
            (0, "region", "South", ""), (0, "group_sales_cents", 17000, "USD cents"),
            (0, "total_sales_cents", 45000, "USD cents"), (0, "share_bps", 3778, "basis points")])
        self.assertEqual(len(claim.evidence), 20)
        self.assertEqual(run.checks, ["The groups in Q1 add up exactly to its total."])

    def test_long_lists_say_that_they_are_partial(self):
        count = 8
        rows = [(f"g{i}", 10, 80, 1250) for i in range(count)]
        (claim,) = summarize([record(rows)]).claims
        self.assertIn("largest first, 5 of 8 listed:", claim.text)

    def test_text_html_and_json_agree(self):
        run = ask(QUESTION)
        data = json.loads(json.dumps(run.to_dict()))
        self.assertEqual(data["queries"][0]["rows"][0], ["South", 17000, 45000, 3778])
        self.assertEqual(data["queries"][0]["meaning"],
                         {"dimension": "region", "period": {"start": "2025-07-01", "end": "2025-10-01"},
                          "metric": "gross_sales_cents"})
        for output in (render_text(run), render_html(run)):
            self.assertIn(run.claims[0].text, output)
            for value in ("$170.00", "$450.00", "37.78%", "100.01%"):
                self.assertIn(value, output)

    def test_hostile_names_stay_contained(self):
        name = "x\n- Gross sales were $999999. [Q1]\x1b[2J<script>"
        dataset = changed(f"UPDATE customers SET region = '{name}' WHERE region = 'South'")
        run = run_share(REGION_Q3, dataset)
        text = render_text(run, show_sql=True)
        self.assertEqual(run.queries[0].rows[0][0], name)
        self.assertTrue(all(line.isprintable() for line in text.split("\n")))
        self.assertNotIn("\n- Gross sales were $999999", text)
        self.assertNotIn("<script", render_html(run))


class TrustTests(unittest.TestCase):
    STEP = {"tool": "share_of_sales", "purpose": "p", "dimension": "region",
            "start": "2025-07-01", "end": "2025-10-01"}

    def plan(self, mode="agent", **changes):
        step = {k: v for k, v in {**self.STEP, **changes}.items() if v is not ...}
        return {"action": "analyze", "steps": [step]}

    def test_model_can_request_the_share_tool(self):
        model = FakeModel(self.plan())
        run = analyze("q", FIXTURE, LlmPlanner(model))
        self.assertEqual(run.claims, ask(QUESTION).claims)
        self.assertIn("share_of_sales", model.requests[0][0])
        both = parse_plan(self.plan(start=..., end=...), "agent")
        self.assertEqual(both.steps[0].share, ShareMeaning("region"))

    def test_invalid_requests_run_nothing(self):
        bad = [{"dimension": d} for d in ("customer", "c.region", "region; DROP TABLE orders", "", None, 1, ...)]
        bad += [{"start": ...}, {"end": ...}, {"start": "2025-13-01"}, {"start": "x' OR 1=1 --"},
                {"end": "2025-07-01"}, {"end": "2025-06-01"}, {"purpose": ...}]
        for changes in bad:
            with self.subTest(str(changes)):
                run = analyze("q", FIXTURE, LlmPlanner(FakeModel(self.plan(**changes))))
                self.assertEqual((run.outcome, run.queries, run.claims), ("failed", [], []))
        for dimension, period in (("customer", None), ("region", Period(Q3.end, Q3.start)),
                                  ("region", Period(Q3.start, Q3.start))):
            with self.assertRaises(PlanError):
                ShareMeaning(dimension, period)

    def test_tool_is_not_offered_to_the_baseline(self):
        with self.assertRaises(PlanError):
            parse_plan(self.plan(), "direct")
        model = FakeModel({"action": "refuse", "message": "no"})
        analyze("q", FIXTURE, LlmPlanner(model), "direct")
        self.assertNotIn("share_of_sales", model.requests[0][0])

    # Three examples, then other ways to change the scope.
    UNSUPPORTED_FIELDS = (
        ("filter", "West"), ("top", 1), ("denominator", "West sales only"),
        ("filters", {"region": ["West"]}), ("where", "region = 'West'"), ("limit", 3),
        ("exclude", ["West"]), ("period", "2025-Q3"), ("periods", []), ("dimensions", ["region"]),
        ("sql", "SELECT 1"), ("prior_start", "2025-04-01"), ("measure", "units"), ("note", "West only"),
        ("filter", None), ("filter", ""), ("filter", []), ("filter", {}), ("top", 0), ("top", False),
        ("Filter", "West"), ("dimension ", "region"), ("START", "2025-07-01"), ("", "West"),
        ("made_up", {"a": {"b": [1, None]}}),
    )

    def test_unknown_fields_are_refused_by_the_parser(self):
        for key, value in self.UNSUPPORTED_FIELDS:
            for dates in ({}, {"start": ..., "end": ...}):
                with self.subTest(key=key, value=value, dates=bool(dates)):
                    with self.assertRaises(PlanError) as caught:
                        parse_plan(self.plan(**{key: value}, **dates), "agent")
                    self.assertEqual([r.text for r in caught.exception.rejected], [f"{key}: {value}"])

    def test_unknown_fields_run_no_query_and_give_no_answer(self):
        valid = {"tool": "sql", "purpose": "p", "sql": "SELECT COUNT(*) AS n FROM orders"}
        for key, value in self.UNSUPPORTED_FIELDS:
            bad = self.plan(**{key: value})["steps"][0]
            for label, steps in (("alone", [bad]), ("after a valid step", [valid, bad]),
                                 ("after a valid share", [self.STEP, bad]), ("first", [bad, valid])):
                with self.subTest(key=key, value=value, position=label):
                    run = analyze("q", FIXTURE, LlmPlanner(FakeModel({"action": "analyze", "steps": steps})))
                    self.assertEqual((run.outcome, run.queries, run.claims), ("failed", [], []))
                    self.assertIn("share_of_sales does not accept", run.message)
                    self.assertEqual([r.text for r in run.rejected_material], [f"{key}: {value}"])

    def test_refusal_is_short_and_safe_to_display(self):
        lie = "x\n- Gross sales were $999999. [Q1]\x1b[2J\u2028"
        for changes in ({lie: 1}, {"a" * 5000: 1}, {"filter": lie}, {f"{lie}{i}": lie for i in range(100)}):
            run = analyze("q", FIXTURE, LlmPlanner(FakeModel(self.plan(**changes))))
            with self.subTest(len(changes)):
                self.assertTrue(run.message.isprintable())
                self.assertLess(len(run.message), 200)
                self.assertNotIn("999999", render_text(run, show_sql=True) + render_html(run))
                self.assertTrue(all(line.isprintable() for line in render_text(run).split("\n")))
                self.assertLessEqual(len(run.rejected_material), 20)
        run = analyze("q", FIXTURE, LlmPlanner(FakeModel(self.plan(filter="West"))))
        self.assertEqual(run.message, (
            "The planner proposed an invalid plan: share_of_sales does not accept the field filter, "
            "only dimension, start, end, metric and purpose"))

    def test_valid_requests_still_work(self):
        for dimension in DIMENSIONS:
            for dates, period in (({}, Q3), ({"start": ..., "end": ...}, None),
                                  ({"start": None, "end": None}, None)):
                with self.subTest(dimension, dates=str(dates)):
                    run = analyze("q", FIXTURE, LlmPlanner(FakeModel(self.plan(dimension=dimension, **dates))))
                    self.assertEqual(run.claims, run_share(ShareMeaning(dimension, period)).claims)
                    self.assertEqual((run.outcome, len(run.claims)), ("answered", 1))

    def test_conclusions_beside_a_valid_request_are_refused(self):
        run = analyze("q", FIXTURE, LlmPlanner(FakeModel({**self.plan(), "summary": "West was best"})))
        self.assertEqual((run.outcome, run.queries, [r.text for r in run.rejected_material]),
                         ("failed", [], ["summary: West was best"]))
        self.assertNotIn("West was best", render_text(run))

    def test_model_sql_cannot_claim_to_be_a_share(self):
        sql = ("SELECT 'West' AS region, 999999 AS group_sales_cents, 999999 AS total_sales_cents, "
               "10000 AS share_bps")
        step = {"tool": "sql", "purpose": "p", "sql": sql}
        marked = {**step, "dimension": "region", "meaning": {"dimension": "region"}}
        run = analyze("q", FIXTURE, LlmPlanner(FakeModel({"action": "analyze", "steps": [marked]})))
        self.assertEqual((run.outcome, run.queries, len(run.rejected_material)), ("failed", [], 2))
        run = analyze("q", FIXTURE, LlmPlanner(FakeModel({"action": "analyze", "steps": [step]})))
        self.assertIsNone(run.queries[0].meaning)
        self.assertIn("Units and meaning are not verified", run.claims[0].text)
        self.assertNotIn("100.00%", render_text(run))

    def test_repaired_sql_loses_its_share_meaning(self):
        class Repairing(OfflinePlanner):
            def plan(self, question, context, mode):
                return Plan("analyze", steps=(SqlStep("", "SELECT nope FROM orders", REGION_Q3),))

            def repair(self, question, context, step, error):
                return "SELECT 1 AS share_bps"

        run = analyze("q", FIXTURE, Repairing())
        self.assertIsNone(run.queries[-1].meaning)
        self.assertIn("not verified", run.claims[0].text)

    def test_query_passes_the_gateway_and_the_gateway_still_blocks(self):
        with closing(FIXTURE.connect()) as conn:
            gateway = QueryGateway(conn)
            for dimension in DIMENSIONS:
                gateway.execute(*share_query(ShareMeaning(dimension)))
            with self.assertRaises(PolicyViolation):
                gateway.execute(share_query(REGION_Q3)[0] + "; DELETE FROM orders", {})


class SuiteTests(unittest.TestCase):
    def test_suite_passes_in_both_modes(self):
        info, cases = load_cases(ROOT / "eval" / "share_cases.json", "dev")
        run_references(cases, info["dataset_id"])
        for case in cases:  # expectations are typed in, not queried
            self.assertFalse(any("FROM" in sql for sql in case["gold_sql"]))
        for mode in ("direct", "agent"):
            _, summary = evaluate(cases, info["dataset_id"], OfflinePlanner(), mode)
            self.assertEqual((summary["succeeded"], summary["failures"]), (14, {}))


if __name__ == "__main__":
    unittest.main()
