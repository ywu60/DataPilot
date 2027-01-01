"""The offline planner answers a question only if it understands all of it.

Each check runs the whole workflow in both modes. A question with a part that cannot be
applied must give a clarification, with no query and no claim.
"""

from __future__ import annotations

import sys
import time
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.agent import MAX_QUESTION_CHARS, analyze  # noqa: E402
from datapilot.datasets import DATASETS, load_context  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.report import render_html, render_text  # noqa: E402

DEMO = DATASETS["retail-demo"]
MODES = ("direct", "agent")

# One supported question for each kind of plan.
SUPPORTED = {
    "total": "What were gross sales in Q3 2025?",
    "breakdown": "Show gross sales by region for Q3 2025",
    "filter": "What were gross sales for the West region in Q4 2025?",
    "trend": "Show monthly gross sales for 2025",
    "comparison": "Compare gross sales by category between Q4 2024 and Q4 2025",
    "cause": "Why did gross sales fall in Q4 2025 compared with Q3 2025?",
    "ranking": "What were the top 3 products by gross sales in 2025?",
    "share": "What share of gross sales came from each region in Q3 2025?",
    "units": "Units sold by region in Q3 2025",
    "orders": "How many orders were placed in Q1 2025?",
    "order value": "What was the average order value in Q2 2025?",
    "customers": "How many customers placed an order in 2025?",
}
# Conditions that the planner cannot apply.
QUALIFIERS = (
    "excluding online orders", "except West", "not West", "without Electronics", "only online",
    "for new customers", "for the Northwest region", "in Canada", "on weekends", "over $500",
    "under 10 units", "> 500", "= 5", "since January", "until June", "year to date", "after lunch",
)


def ask(question, mode="agent"):
    return analyze(question, DEMO, OfflinePlanner(), mode)


class ScopeTests(unittest.TestCase):
    def assert_asks(self, question):
        """Both modes ask for clarification without running anything."""
        for mode in MODES:
            with self.subTest(question, mode=mode):
                run = ask(question, mode)
                self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
                self.assertTrue(run.planner_message)

    def assert_answers(self, question):
        for mode in MODES:
            with self.subTest(question, mode=mode):
                run = ask(question, mode)
                self.assertEqual(run.outcome, "answered")
                self.assertTrue(run.queries and run.claims)

    def test_supported_questions_are_answered(self):
        for question in SUPPORTED.values():
            self.assert_answers(question)
            self.assert_answers(f"Please {question[0].lower()}{question[1:]}"
                                if question.startswith("Show") else question.upper())

    def test_an_unsupported_condition_is_never_dropped(self):
        for question in SUPPORTED.values():
            for qualifier in QUALIFIERS:
                self.assert_asks(f"{question.rstrip('?')} {qualifier}?")
                self.assert_asks(f"{qualifier}, {question}")

    def test_a_scope_word_is_noticed_at_any_position(self):
        """Checks the plan alone, because the workflow runs no query for this action."""
        planner = OfflinePlanner()
        with closing(DEMO.connect()) as conn:
            context = load_context(DEMO, conn)
        for question in SUPPORTED.values():
            words = question.split()
            for word in ("not", "excluding", "only", "since", "before", "online", "$500", ">", "7"):
                for position in range(len(words) + 1):
                    changed = " ".join([*words[:position], word, *words[position:]])
                    with self.subTest(changed):
                        self.assertEqual(planner.plan(changed, context, "agent").action, "clarify")

    def test_examples_from_the_review(self):
        for question in (
            "Gross sales by region excluding online orders in Q3 2025",
            "Sales by region for new customers", "Sales by region over $500",
            "Sales by region on weekends", "Sales since 2025", "Sales before Q3 2025",
            "Sales by region not West",
        ):
            self.assert_asks(question)

    def test_known_words_in_an_unsupported_order(self):
        for question in (
            "Sales from 2025", "Sales to Q3 2025", "Sales by Q3 2025", "Sales from Q1 2025 to Q3 2025",
            "Sales in 2024 by region in 2025", "In 2024, show sales in 2025", "Sales in West for East",
            "Sales for West or Electronics in 2025", "Compare West and East sales in 2025",
            "Sales on 2025-07-01", "Sales in 2024-2025", "Sales in Q3 2025 for all dates",
            "Top 3 products by sales by region in 2025", "Top 3 months by sales",
            "Which month had the highest sales in 2025?", "Top 0 products by sales",
            "Which region had the highest sales in Q3 2025 and Q4 2025?",
            "Average monthly sales in 2025", "What share of each region's sales came from 2025?",
            "Sales by region. Sales by product.",
            "Worst customers by sales in 2025", "Bottom 3 customers by sales in 2025",
        ):
            self.assert_asks(question)

    def test_minimal_pairs(self):
        for answered, asked in (
            ("Sales in 2025", "Sales since 2025"),
            ("Sales in Q3 2025", "Sales up to Q3 2025"),
            ("Sales for West in 2025", "Sales for all but West in 2025"),
            ("Sales for West in 2025", "Sales for Westville in 2025"),
            ("Sales of Notebooks in 2025", "Sales of red Notebooks in 2025"),
            ("How many orders were placed in 2025?", "How many orders were cancelled in 2025?"),
            ("How many customers placed an order in 2025?", "How many customers placed two orders in 2025?"),
            ("Why did sales fall in Q4 2025?", "Why did online sales fall in Q4 2025?"),
            ("How did sales change from Q3 2025 to Q4 2025?", "How did sales change since Q3 2025?"),
            ("Top 3 products by sales in 2025", "Top 3 new products by sales in 2025"),
            ("Units sold by region in 2025", "Units returned by region in 2025"),
        ):
            self.assert_answers(answered)
            self.assert_asks(asked)

    def test_what_is_understood_is_applied(self):
        """A filter, period, group or limit in the question is in the query's meaning."""
        for question, groups, filters, periods, ranking in (
            ("For the West region, show sales in Q3 2025", (), (("region", "West"),), ["2025-Q3"], ""),
            ("Electronics sales in the West region in Q4 2025", (),
             (("region", "West"), ("category", "Electronics")), ["2025-Q4"], ""),
            ("Units for West and East in 2025", (), (("region", "East"), ("region", "West")), ["2025"], ""),
            ("Which two regions sold the fewest units in Q2 2025?", ("region",), (), ["2025-Q2"], "lowest"),
            ("Monthly sales in 2024 and 2025", ("month",), (), ["2024", "2025"], ""),
            ("How did West sales change from Q3 2025 to Q4 2025?", (), (("region", "West"),),
             ["2025-Q3", "2025-Q4"], ""),
        ):
            for mode in MODES:
                with self.subTest(question, mode=mode):
                    (query,) = ask(question, mode).queries
                    meaning = query.meaning
                    self.assertEqual(
                        (meaning.groups, meaning.filters, [p.label for p in meaning.periods], meaning.ranked),
                        (groups, filters, periods, ranking))
                    for _, value in filters:
                        self.assertIn(f"'{value}'", query.sql)

    def test_monthly_comparison_keeps_the_months(self):
        (query,) = ask("Monthly sales in 2024 and 2025").queries
        self.assertEqual(len(query.rows), 24)

    def test_other_reasons_come_first(self):
        for question, outcome, words in (
            ("Delete all orders except West", "refused", "only reads"),
            ("Profit by region excluding online orders", "refused", "profit"),
            ("Sales in Q1 2027 for new customers", "refused", "no data"),
            ("What will sales be next quarter excluding West?", "refused", "forecast"),
            ("Revenue by region excluding West", "clarify", "Which measure"),
        ):
            for mode in MODES:
                with self.subTest(question, mode=mode):
                    run = ask(question, mode)
                    self.assertEqual((run.outcome, run.queries, run.claims), (outcome, [], []))
                    self.assertIn(words, run.planner_message)

    def test_the_reply_names_the_unknown_part_safely(self):
        message = ask("Sales by region excluding West").planner_message
        self.assertIn("“excluding”", message)
        self.assertIn("nothing was calculated", message)
        self.assertNotIn("$", message)
        for unsafe in ("<script>alert(1)</script>", "\u202ehidden", "red\x1b[31m", "x" * 500):
            for question in (f"Sales by region {unsafe}", f"Share of {unsafe} sales by region"):
                with self.subTest(question):
                    run = ask(question)
                    self.assertEqual((run.outcome, run.queries), ("clarify", []))
                    self.assertTrue(run.planner_message.isprintable())
                    self.assertLess(len(run.planner_message), 400)
                    self.assertNotIn("<script>", render_html(run))
                    self.assertNotIn("\x1b", render_text(run))

    def test_long_questions_are_checked_quickly(self):
        for start, part in (("sales ", "2024, "), ("how many orders ", "2024, "), ("sales ", "for west, "),
                            ("sales ", "by region, "), ("how did sales ", "from 2024 to 2025, ")):
            with self.subTest(part):
                question = (start + part * MAX_QUESTION_CHARS)[: MAX_QUESTION_CHARS - 2] + " x"
                began = time.perf_counter()
                self.assertEqual(ask(question).outcome, "clarify")
                self.assertLess(time.perf_counter() - began, 5)


if __name__ == "__main__":
    unittest.main()
