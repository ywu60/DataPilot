"""Comparisons and shares of units and orders, incomplete periods, and the line chart."""

import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.agent import analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.plan import PlanError, QueryRecord, MetricMeaning, parse_plan  # noqa: E402
from datapilot.report import chart_svg  # noqa: E402

DEMO, FIXTURE = DATASETS["retail-demo"], DATASETS["retail-fixture"]
Q3, Q4 = ("2025-07-01", "2025-10-01"), ("2025-10-01", "2026-01-01")


def ask(question, dataset=DEMO, mode="agent"):
    return analyze(question, dataset, OfflinePlanner(), mode)


def value(sql, *values):
    with closing(DEMO.connect()) as conn:  # not through the program's own queries
        return conn.execute(sql, values).fetchall()


class MeasureTests(unittest.TestCase):
    def test_changes_match_separate_sql(self):
        for words, sql in (
            ("units sold", "SELECT SUM(quantity) FROM order_items JOIN orders USING (order_id) WHERE order_date >= ? AND order_date < ?"),
            ("the number of orders", "SELECT COUNT(*) FROM orders WHERE order_date >= ? AND order_date < ?"),
        ):
            before, after = value(sql, *Q3)[0][0], value(sql, *Q4)[0][0]
            for mode in ("agent", "direct"):
                with self.subTest(words, mode=mode):
                    run = ask(f"How did {words} change from Q3 2025 to Q4 2025?", mode=mode)
                    self.assertEqual((run.outcome, run.queries[0].rows[0][:3]), ("answered", (before, after, after - before)))
                    self.assertIn(f"{before:,}", run.claims[0].text)
                    self.assertNotIn("$", run.claims[0].text)

    def test_shares_match_separate_sql_and_add_up(self):
        run = ask("What share of orders came from each region in Q3 2025?")
        expected = dict(value("SELECT region, COUNT(*) FROM orders JOIN customers USING (customer_id) "
                              "WHERE order_date >= ? AND order_date < ? GROUP BY region", *Q3))
        self.assertEqual({row[0]: row[1] for row in run.queries[0].rows}, expected)
        run = ask("Share of units by category in Q3 2025")
        expected = dict(value("SELECT category, SUM(quantity) FROM order_items JOIN orders USING (order_id) JOIN products "
                              "USING (product_id) WHERE order_date >= ? AND order_date < ? GROUP BY category", *Q3))
        self.assertEqual({row[0]: row[1] for row in run.queries[0].rows}, expected)
        self.assertIn("add up exactly", " ".join(run.checks))

    def test_orders_are_never_split_by_product(self):
        """One order can contain several products, so the parts would add up to more than the total."""
        for question in ("Share of orders by product in 2025",
                         "Which products drove the fall in number of orders from Q3 2025 to Q4 2025?"):
            with self.subTest(question):
                run = ask(question)
                self.assertEqual((run.outcome, run.queries), ("clarify", []))
                self.assertIn("by region only", run.planner_message)
        run = ask("Why did the number of orders fall in Q4 2025 compared with Q3 2025?")
        self.assertEqual([query.meaning.dimension for query in run.queries], ["", "region"])
        step = {"tool": "share_of_sales", "purpose": "x", "dimension": "product", "metric": "orders"}
        with self.assertRaisesRegex(PlanError, "region only"):
            parse_plan({"action": "analyze", "steps": [step]}, "agent")
        for metric in ("customers", "average_order_value_cents", "", None, 1, ["units"]):
            with self.subTest(metric), self.assertRaisesRegex(PlanError, "metric must be"):
                parse_plan({"action": "analyze", "steps": [{**step, "dimension": "region", "metric": metric}]}, "agent")


class IncompleteTests(unittest.TestCase):
    def test_a_period_that_the_data_covers_in_part_is_named(self):
        run = ask("Gross sales in 2025", FIXTURE)
        self.assertEqual(run.limitations, ("The data covers 2025-06-30 to 2026-01-01, so 2025 is not complete.",))
        self.assertEqual(ask("Gross sales in Q3 2025", FIXTURE).limitations, ())
        self.assertEqual(ask("Gross sales in 2025").limitations, ())


class LineTests(unittest.TestCase):
    def chart(self, rows, **meaning):
        return chart_svg(QueryRecord("Q1", "", {}, "ok", ("month", "units"), tuple(rows),
                                     meaning=MetricMeaning("units", ("month",), **meaning)))

    def test_months_are_a_line(self):
        run = ask("monthly gross sales in 2025")
        svg = chart_svg(run.queries[0])
        self.assertEqual((svg.count('class="point"'), svg.count('class="series"')), (12, 1))
        high = max(run.queries[0].rows, key=lambda row: row[1])
        self.assertIn(f"{high[0]}: ${high[1] / 100:,.2f}", svg)

    def test_a_month_without_sales_leaves_a_gap(self):
        svg = self.chart([("2025-01", 1), ("2025-02", 2), ("2025-04", 3), ("2025-05", 1)])
        path = svg.split('class="series" d="')[1].split('"')[0]
        self.assertEqual((path.count("M"), path.count("L")), (2, 2))
        across = self.chart([("2024-11", 1), ("2024-12", 2), ("2025-01", 3)])
        self.assertEqual(across.split('class="series" d="')[1].split('"')[0].count("M"), 1)

    def test_other_results_are_not_a_line(self):
        rows = [("2025-03", 9), ("2025-01", 5), ("2025-02", 1)]
        self.assertNotIn("series", self.chart(rows, ranked="highest", limit=3))  # not in order of time


if __name__ == "__main__":
    unittest.main()
