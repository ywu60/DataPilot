"""Gross-sales breakdowns: amounts, checks, scope, summaries and trust boundaries.

Expected figures were added up by hand from the fixture's rows, listed here in
cents. They never come from the SQL under test.

    06-30 North Backpack 4000     | 10-01 North Desk Chair 29000
    07-01 North Notebook 5000     | 11-20 South Notebook 5500
    07-01 North Backpack 8000     | 12-05 West  Backpack 8400
    08-15 South Desk Chair 15000  | 12-31 East  Backpack 4200
    08-15 South Notebook 2000     | 12-31 East  Notebook 1100
    09-10 North Notebook 3000     | 01-01 West  Desk Chair 14500 (2026)
    09-30 West  Backpack 12000    | Central and Desk Lamp: never sold
"""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_llm import FakeModel  # noqa: E402
from test_share import changed  # noqa: E402

from datapilot.agent import analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.evidence import summarize  # noqa: E402
from datapilot.gateway import Limits, PolicyViolation, QueryGateway, SqlError  # noqa: E402
from datapilot.llm import PROMPT_VERSION, LlmPlanner  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.plan import BreakdownMeaning, Period, PlanError, QueryRecord, parse_plan  # noqa: E402
from datapilot.report import chart_svg, render_html, render_text  # noqa: E402

FIXTURE, DEMO = DATASETS["retail-fixture"], DATASETS["retail-demo"]
Q3, Q4 = ("2025-07-01", "2025-10-01"), ("2025-10-01", "2026-01-01")
EXPECTED = {
    ("region", Q3): [("South", 17000), ("North", 16000), ("West", 12000), ("Central", 0), ("East", 0)],
    ("product", Q3): [("Backpack", 20000), ("Desk Chair", 15000), ("Notebook", 10000), ("Desk Lamp", 0)],
    ("category", Q3): [("Accessories", 20000), ("Furniture", 15000), ("Stationery", 10000)],
    ("region", Q4): [("North", 29000), ("West", 8400), ("South", 5500), ("East", 5300), ("Central", 0)],
    ("product", Q4): [("Desk Chair", 29000), ("Backpack", 12600), ("Notebook", 6600), ("Desk Lamp", 0)],
    ("category", Q4): [("Furniture", 29000), ("Accessories", 12600), ("Stationery", 6600)],
    ("region", None): [("North", 49000), ("West", 34900), ("South", 22500), ("East", 5300), ("Central", 0)],
    ("product", None): [("Desk Chair", 58500), ("Backpack", 36600), ("Notebook", 16600), ("Desk Lamp", 0)],
    ("category", None): [("Furniture", 58500), ("Accessories", 36600), ("Stationery", 16600)],
}
TOTALS = {Q3: 45000, Q4: 48200, None: 111700}


def step(dimension="region", period=Q3, **extra):
    dates = {"start": period[0], "end": period[1]} if period else {}
    return {"tool": "sales_breakdown", "purpose": "Sales", "dimension": dimension, **dates, **extra}


def plan(*steps):
    return {"action": "analyze", "steps": list(steps)}


def run(*steps, dataset=FIXTURE, limits=Limits(), mode="agent"):
    """The whole path from a model's reply to the finished run."""
    return analyze("Sales?", dataset, LlmPlanner(FakeModel(plan(*steps))), mode, limits)


def ask(question, dataset=FIXTURE, mode="agent"):
    return analyze(question, dataset, OfflinePlanner(), mode)


def injected(change):
    """Replace the grouped result after it has been read from the database."""
    original = QueryGateway.execute

    def execute(self, sql, params={}):
        data = original(self, sql, params)
        return change(data) if "GROUP BY" in sql else data
    return mock.patch.object(QueryGateway, "execute", execute)


class AmountTests(unittest.TestCase):
    def test_every_dimension_and_period(self):
        for (dimension, period), rows in EXPECTED.items():
            with self.subTest(dimension, period=period):
                result = run(step(dimension, period))
                total, grouped = result.queries
                self.assertEqual(result.outcome, "answered", result.message)
                self.assertEqual((total.columns, total.rows), (("gross_sales_cents",), ((TOTALS[period],),)))
                self.assertEqual((grouped.columns, list(grouped.rows)), ((dimension, "gross_sales_cents"), rows))
                self.assertEqual(sum(amount for _, amount in rows), TOTALS[period])
                self.assertTrue(all(type(amount) is int for _, amount in grouped.rows))
                self.assertIn("adds up exactly to the total in Q1", result.checks[0])

    def test_the_end_date_is_excluded_and_the_start_included(self):
        for period, name, amount in (
            (("2025-06-30", "2025-07-01"), "North", 4000), (("2025-09-30", "2025-10-01"), "West", 12000),
            (("2025-12-31", "2026-01-01"), "East", 5300), (("2026-01-01", "2026-01-02"), "West", 14500),
        ):
            result = run(step("region", period))
            with self.subTest(period):
                self.assertEqual(result.queries[0].rows, ((amount,),))
                self.assertEqual(result.queries[1].rows[0], (name, amount))

    def test_a_category_adds_up_several_products(self):
        lamp = changed("INSERT INTO order_items VALUES (102, 3, 4, 1, 700)")
        rows = run(step("category"), dataset=lamp).queries[1].rows
        self.assertEqual(rows, (("Accessories", 20000), ("Furniture", 15700), ("Stationery", 10000)))

    def test_dates_are_parameters_and_the_total_has_no_grouping_join(self):
        total, grouped = run(step("product")).queries
        for record in (total, grouped):
            self.assertEqual(record.params, {"period_start": Q3[0], "period_end": Q3[1]})
            self.assertNotIn("2025", record.sql)
        for table in ("products", "customers", "GROUP BY"):
            self.assertNotIn(table, total.sql)
        self.assertEqual(run(step("product", None)).queries[1].params, {})


class SummaryTests(unittest.TestCase):
    def claims(self, result):
        return [claim.text for claim in result.claims]

    def test_summary_is_cited_from_the_rows(self):
        result = run(step())
        self.assertEqual(self.claims(result), [
            "Gross sales in 2025-Q3: $450.00.",
            "Gross sales by region in 2025-Q3, largest first: “South” $170.00; “North” $160.00; "
            "“West” $120.00; “Central” $0.00; “East” $0.00.",
        ])
        self.assertEqual(result.claims[1].scope, (
            "order dates from 2025-07-01 up to but not including 2025-10-01", "every region, without filters"))
        for claim in result.claims:
            for cell in claim.evidence:
                record = result.queries[int(cell.query_id[1:]) - 1]
                self.assertEqual(record.rows[cell.row][record.columns.index(cell.column)], cell.value)
                self.assertEqual(cell.unit, "USD cents" if cell.column == "gross_sales_cents" else "")
        self.assertEqual(len(result.claims[1].evidence), 10)

    def test_all_dates_are_labelled(self):
        result = run(step("category", None))
        self.assertEqual(self.claims(result)[0], "Gross sales for all recorded dates: $1,117.00.")
        self.assertIn("Gross sales by category for all recorded dates, largest first", self.claims(result)[1])
        self.assertEqual(result.claims[1].scope[0], "all recorded order dates")

    def test_long_lists_are_marked_as_partial(self):
        result = run(step("product", Q4), dataset=DEMO)
        self.assertIn("largest first, 5 of 12 listed: “Desk Chair” $15,120.00", self.claims(result)[1])
        self.assertEqual(self.claims(result)[2], "Gross sales by product in 2025-Q4, lowest: “Desk Lamp” $0.00.")

    def test_ties_are_not_ranked(self):
        # North sells 1,000 more in Q3, so it ties with South at 17,000.
        tied = changed("INSERT INTO order_items VALUES (104, 2, 1, 2, 500)")
        result = run(step(), dataset=tied)
        self.assertEqual(result.queries[1].rows[:2], (("North", 17000), ("South", 17000)))
        self.assertIn("equal sales; those are listed by name, not by rank", result.limitations[0])
        extra = [f"INSERT INTO products VALUES ({n}, 'Unsold {n}', 'New')" for n in range(5, 9)]
        result = run(step("product"), dataset=changed(*extra))
        self.assertFalse(any("lowest" in text for text in self.claims(result)))
        self.assertTrue(any("tie for the lowest" in note for note in result.limitations))

    def test_one_group(self):
        result = run(step(), dataset=changed("UPDATE customers SET region = 'Only'"))
        self.assertEqual(self.claims(result)[1], "Gross sales by region in 2025-Q3: “Only” $450.00.")
        self.assertEqual(result.limitations, ())

    def test_no_sales(self):
        result = run(step("region", ("2025-07-02", "2025-07-03")))
        self.assertEqual([amount for _, amount in result.queries[1].rows], [0] * 5)
        self.assertEqual(self.claims(result), [
            "Gross sales in 2025-07-02 to 2025-07-02: $0.00.",
            "Gross sales by region in 2025-07-02 to 2025-07-02: no sales for any region."])
        self.assertEqual(result.limitations, ())

    def test_no_groups(self):
        empty = changed(*(f"DELETE FROM {t}" for t in ("order_items", "orders", "products", "customers")))
        for dimension in ("region", "product", "category"):
            result = run(step(dimension), dataset=empty)
            with self.subTest(dimension):
                self.assertEqual((result.outcome, result.queries[1].rows), ("answered", ()))
                self.assertEqual(self.claims(result), ["Gross sales in 2025-Q3: $0.00."])
                self.assertEqual(result.limitations, (f"Q2: the data contains no {dimension} to show.",))


class CheckTests(unittest.TestCase):
    def test_wrong_results_release_nothing(self):
        def rows(edit):
            return lambda data: dataclasses.replace(data, rows=tuple(edit(list(data.rows))))
        for label, change, problem in (
            ("wrong amount", rows(lambda r: [("South", 17001), *r[1:]]), "add up to 45001, expected 45000"),
            ("missing with sales", rows(lambda r: r[1:]), "exactly the known groups"),
            ("missing at zero", rows(lambda r: r[:-1]), "exactly the known groups"),
            ("repeated", rows(lambda r: [*r, ("East", 0)]), "more than once"),
            ("unknown group", rows(lambda r: [*r, ("Mars", 0)]), "exactly the known groups"),
            ("renamed", rows(lambda r: [("Mars", 17000), *r[1:]]), "exactly the known groups"),
            ("fraction", rows(lambda r: [("South", 17000.0), *r[1:]]), "whole number of cents"),
            ("missing value", rows(lambda r: [*r[:-1], ("East", None)]), "whole number of cents"),
            ("negative", rows(lambda r: [("South", 17001), *r[1:-1], ("East", -1)]), "whole number of cents"),
            ("empty", rows(lambda r: []), "exactly the known groups"),
            ("columns", lambda d: dataclasses.replace(d, columns=("region", "x")), "expected columns"),
        ):
            with self.subTest(label), injected(change):
                result = run(step())
                self.assertEqual((result.outcome, result.claims, result.checks), ("failed", [], []))
                self.assertIn(problem, result.message)
                self.assertNotIn("$170.00;", render_text(result))

    def test_wrong_order_is_not_summarized(self):
        with injected(lambda data: dataclasses.replace(data, rows=data.rows[::-1])):
            result = run(step())
        self.assertEqual(len(result.claims), 1)
        self.assertIn("not in the expected order", result.limitations[0])

    def test_a_cut_result_is_not_summarized_or_charted(self):
        result = run(step(), limits=Limits(max_rows=3))
        self.assertTrue(result.queries[1].truncated)
        self.assertEqual([c.text for c in result.claims], ["Gross sales in 2025-Q3: $450.00."])
        self.assertIn("cut short", result.limitations[0])
        self.assertFalse(any("adds up" in check for check in result.checks))
        self.assertNotIn("<svg", render_html(result))
        self.assertIn("more rows not shown", render_text(result))

    def test_query_errors_stop_without_repair(self):
        for error, outcome in ((PolicyViolation("no"), "rejected"), (SqlError("bad"), "failed")):
            with self.subTest(outcome), mock.patch.object(QueryGateway, "execute", side_effect=error):
                model = FakeModel(plan(step()), {"sql": "SELECT 1 AS n"})
                result = analyze("q", FIXTURE, LlmPlanner(model))
                self.assertEqual((result.outcome, result.claims, len(model.requests)), (outcome, [], 1))


class PlanTests(unittest.TestCase):
    GOOD = {"tool": "sql", "purpose": "p", "sql": "SELECT 2 AS n"}

    def test_valid_steps(self):
        parsed = parse_plan(plan(step()), "agent").steps[0]
        self.assertEqual(parsed.breakdown, BreakdownMeaning("region", Period(date(2025, 7, 1), date(2025, 10, 1))))
        self.assertIsNone(parse_plan(plan(step("region", None, start=None, end=None)), "agent").steps[0].breakdown.period)

    def test_invalid_steps_run_nothing_even_after_a_valid_one(self):
        unknown = ("filter", "filters", "top", "limit", "denominator", "metric", "meaning", "sql", "dimensions",
                   "params", "order", "prior_start", "Dimension", "x\x1b[2J")
        bad = [step(**{name: value}) for name in unknown for value in ("West", None, [])]
        bad += [step(dimension) for dimension in (
            "month", "customer", "Region", "", None, 5, ["region"], "c.region", "region; DROP TABLE orders",
            "region\x1b[2J")]
        bad += [step(period=None, start="2025-07-01"), step(period=None, end="2025-07-01"),
                step(period=("2025-10-01", "2025-07-01")), step(period=("2025-07-01", "2025-07-01")),
                step(period=("2025-02-30", "2025-07-01")), step(period=("Q3", "Q4")), step(period=(1, 2)),
                {k: v for k, v in step().items() if k != "purpose"},
                {k: v for k, v in step().items() if k != "dimension"}]
        for item in bad:
            with self.subTest(ascii(item)):
                result = run(self.GOOD, step(), item)
                self.assertEqual((result.outcome, result.queries, result.claims), ("failed", [], []))
                self.assertTrue(result.message.isprintable())

    def test_the_fields_stay_separate_from_other_tools(self):
        for other in ({**self.GOOD, "dimension": "region"}, {**self.GOOD, "start": "2025-07-01"}):
            with self.assertRaises(PlanError):
                parse_plan(plan(other), "agent")

    def test_direct_mode_cannot_use_it(self):
        result = run(step(), mode="direct")
        self.assertEqual((result.outcome, result.queries), ("failed", []))

    def test_repeated_fields_in_the_reply_are_refused(self):
        raw = json.dumps(plan(step())).replace('"dimension"', '"dimension": "product", "dimension"')
        result = analyze("q", FIXTURE, LlmPlanner(FakeModel(raw)))
        self.assertEqual((result.outcome, result.queries), ("failed", []))

    def test_the_prompt_offers_it_to_the_agent_only(self):
        self.assertEqual(PROMPT_VERSION, "9")
        for mode, offered in (("agent", True), ("direct", False)):
            model = FakeModel({"action": "refuse", "message": "m"})
            analyze("q", FIXTURE, LlmPlanner(model), mode)
            self.assertEqual("sales_breakdown" in model.requests[0][0], offered)

    def test_several_tools_in_one_plan(self):
        result = run(step(), step("product", Q4), self.GOOD)
        self.assertEqual([q.query_id for q in result.queries], ["Q1", "Q2", "Q3", "Q4", "Q5"])
        self.assertIn("Q4 has every product once and adds up exactly to the total in Q3.", result.checks)
        self.assertIn("column 1 = 2. Units and meaning are not verified", result.claims[-1].text)


class TrustTests(unittest.TestCase):
    def test_the_same_result_from_a_model_stays_unverified(self):
        ours = run(step()).queries[1]
        sql = ours.sql.replace(":period_start", f"'{Q3[0]}'").replace(":period_end", f"'{Q3[1]}'")
        result = run({"tool": "sql", "purpose": "Gross sales by region in 2025-Q3", "sql": sql})
        self.assertEqual(result.queries[0].rows, ours.rows)
        self.assertIsNone(result.queries[0].meaning)
        self.assertEqual(result.claims, [])
        text = render_text(result)
        self.assertNotIn("$", text)
        self.assertIn("no verified units", text)

    def test_summaries_check_their_own_input(self):
        meaning = BreakdownMeaning("region")
        for columns, rows in ((("region", "x"), (("A", 1),)), (("region", "gross_sales_cents"), (("A", 1.5),)),
                              (("region", "gross_sales_cents"), (("A", 1), ("B", 2)))):
            summary = summarize([QueryRecord("Q1", "", {}, "ok", columns, rows, meaning=meaning)])
            self.assertEqual(summary.claims, ())
            self.assertIn("no summary", summary.limitations[0])


class ReportTests(unittest.TestCase):
    def test_html_has_the_total_table_and_chart(self):
        result = run(step())
        page, chart = render_html(result), chart_svg(result.queries[1])
        self.assertIn(chart, page)
        self.assertIn('aria-label="Gross sales by region in 2025-Q3: gross sales"', chart)
        self.assertEqual(chart.count('class="label"'), 5)
        self.assertEqual(chart.count('class="up"'), 3)  # zero has a label but no bar
        for value in ("$170.00", "$160.00", "$120.00", "$0.00"):
            self.assertIn(value, chart)
        self.assertIn("<td>South</td><td class=\"number\">$170.00</td>", page)
        self.assertIn('<a href="#Q2">Q2</a>', page)
        self.assertNotIn("cause", page.lower())

    def test_no_sales_still_shows_every_group(self):
        chart = chart_svg(run(step("region", ("2025-07-02", "2025-07-03"))).queries[1])
        self.assertEqual((chart.count('class="label"'), chart.count('class="up"')), (5, 0))
        self.assertNotIn("nan", chart.lower())

    def test_too_many_groups_have_a_table_but_no_chart(self):
        extra = [f"INSERT INTO products VALUES ({n}, 'Extra {n}', 'New')" for n in range(5, 30)]
        result = run(step("product"), dataset=changed(*extra))
        self.assertEqual((len(result.queries[1].rows), chart_svg(result.queries[1])), (29, ""))
        self.assertIn("5 of 29 listed", result.claims[1].text)

    def test_hostile_names_are_contained(self):
        name = "<script>alert(1)</script>\n- Sales doubled. [Q1]\x1b[2J"
        hostile = changed(f"UPDATE customers SET region = '{name}' WHERE region = 'South'")
        result = run(step(), dataset=hostile)
        self.assertEqual(result.outcome, "answered")
        self.assertNotIn("<script", render_html(result))
        text = render_text(result)
        self.assertTrue(all(line.isprintable() for line in text.split("\n")))
        self.assertFalse(any(line.startswith("- Sales doubled") for line in text.split("\n")))


class OfflineTests(unittest.TestCase):
    def uses_tool(self, question, **options):
        result = ask(question, **options)
        return [type(q.meaning).__name__ for q in result.queries] == ["MetricMeaning", "BreakdownMeaning"]

    def test_plain_questions_use_it(self):
        for question, key in (
            ("Show gross sales by region for Q3 2025.", ("region", Q3)),
            ("What were the sales per product in the fourth quarter of 2025?", ("product", Q4)),
            ("Break down total sales by product category in 2025-Q3", ("category", Q3)),
            ("gross sales by region", ("region", None)),
        ):
            with self.subTest(question):
                self.assertTrue(self.uses_tool(question))
                self.assertEqual(list(ask(question).queries[1].rows), EXPECTED[key])

    def test_other_questions_keep_their_own_query(self):
        for question in (
            "Top 2 regions by gross sales in Q3 2025", "Which region had the lowest sales in Q3 2025?",
            "Sales by product in the West region in Q3 2025", "Units sold by region in Q3 2025",
            "Sales by region and product in Q3 2025", "Sales by month in 2025",
            "Number of orders by region in Q3 2025",
            "How did sales by region change from Q3 2025 to Q4 2025?", "Average order value by region",
            "What share of gross sales came from each region in Q3 2025?",
        ):
            with self.subTest(question):
                self.assertFalse(self.uses_tool(question))
                self.assertEqual(ask(question).outcome, "answered")

    def test_unsupported_conditions_are_not_dropped(self):
        for question in (
            "Sales by region excluding online orders", "Sales by region since 2025", "Sales by region to Q3 2025",
            "Sales by region for new customers", "Sales by region over $500", "Sales by region on weekends",
            "Orders by region in Q3 2025",  # "orders" alone does not say what to measure
        ):
            for mode in ("direct", "agent"):
                with self.subTest(question, mode=mode):
                    result = ask(question, mode=mode)
                    self.assertEqual((result.outcome, result.queries, result.claims), ("clarify", [], []))

    def test_direct_mode_keeps_one_query(self):
        question = "Show gross sales by region for Q3 2025."
        result = ask(question, mode="direct")
        self.assertEqual(len(result.queries), 1)
        self.assertFalse(self.uses_tool(question, mode="direct"))


if __name__ == "__main__":
    unittest.main()
