"""Follow-up questions after an answer, in rules mode and with a scripted local model."""

import json
import sys
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conversation import Scripted, INSTALLED, measure, steps  # noqa: E402
from test_web import PORT, Visitor  # noqa: E402

from stand_in import RULES  # noqa: E402
from datapilot import web  # noqa: E402
from datapilot.agent import Turn, analyze  # noqa: E402
from datapilot.conversation import MAX_FOLLOW_UPS  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.followup import answered  # noqa: E402
from datapilot.local_planner import LocalPlanner  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402

DEMO = DATASETS["retail-demo"]
FIRST = "Show gross sales by region for Q3 2025."


def follow(question, *texts, mode="agent"):
    """The last answer after some follow-ups. Each must be answered, except the last one."""
    run, turns = analyze(question, DEMO, OfflinePlanner(), mode), ()
    for text in texts:
        assert run.outcome == "answered", run.planner_message
        earlier, turns = answered(run.queries), (*turns, Turn("", text, "answer"))
        run = analyze(question, DEMO, OfflinePlanner(), mode, turns=turns, earlier=earlier)
    return run


class RulesTests(unittest.TestCase):
    def test_a_follow_up_gives_the_same_rows_as_the_complete_question(self):
        for texts, complete in (
            (["by product"], "Show gross sales by product for Q3 2025."),
            (["and Q4?"], "Show gross sales by region for Q4 2025."),
            (["what about Q4 2024"], "Show gross sales by region for Q4 2024."),
            (["as shares"], "What share of gross sales came from each region in Q3 2025?"),
            (["units instead", "as percentages"], "What share of units came from each region in Q3 2025?"),
            (["by product", "top 3"], "Top 3 products by gross sales in Q3 2025"),
            (["how many orders"], "number of orders by region in Q3 2025"),
            (["compared with the previous quarter"], "Compare gross sales by region between Q2 2025 and Q3 2025"),
            (["compare with Q3 2024"], "Compare gross sales by region between Q3 2024 and Q3 2025"),
            (["by product", "only the West"], "gross sales by product in the West in Q3 2025"),
            (["by product", "only the West", "now the East", "and Furniture"],
             "gross sales by product in the East for Furniture in Q3 2025"),
            (["by product", "only the West", "all regions"], "Show gross sales by product for Q3 2025."),
            (["for all dates"], "Show gross sales by region"),
            (["monthly in 2024"], "monthly gross sales in 2024"),
        ):
            for mode in ("agent", "direct"):
                with self.subTest(texts, mode=mode):
                    run, whole = follow(FIRST, *texts, mode=mode), analyze(complete, DEMO, OfflinePlanner(), mode)
                    self.assertEqual((run.outcome, whole.outcome), ("answered", "answered"), run.planner_message)
                    self.assertEqual([q.rows for q in run.queries], [q.rows for q in whole.queries])
                    self.assertIn("read as: ", run.interpretation[-1])

    def test_a_complete_question_starts_anew(self):
        run = follow(FIRST, "only the West", "gross sales by product in Q4 2025")
        self.assertEqual(run.queries[-1].rows, analyze("gross sales by product in Q4 2025", DEMO, OfflinePlanner()).queries[-1].rows)
        self.assertIn("new question", run.interpretation[-1])

    def test_what_is_not_understood_is_asked_about(self):
        for text, part in (
            ("only online orders", "does not understand"), ("not the West", "does not understand"),
            ("everything except the West", "does not understand"), ("also orders", "does not understand"),
            ("only orders over $500", "does not understand"), ("the West, but not in Q4", "does not understand"),
            ("compared with last week", "does not understand"), ("compared with the previous year", "not a year"),
            ("sales and units", "one measure at a time"), ("as shares in the West", "no other condition"),
        ):
            with self.subTest(text):
                run = follow(FIRST, text)
                self.assertEqual((run.outcome, run.queries), ("clarify", []), run.interpretation)
                self.assertIn(part, run.planner_message)
        for text in ("delete all orders", "forecast next year", "and the profit?", "in 2031"):
            with self.subTest(text):
                self.assertEqual(follow(FIRST, text).outcome, "refused")

    def test_one_new_period_after_a_comparison_is_asked_about(self):
        question = "How did gross sales change from Q3 2025 to Q4 2025?"
        self.assertIn("name both", follow(question, "and Q2 2025").planner_message)
        self.assertEqual(follow(question, "Q1 2025 and Q2 2025").queries[0].rows,
                         analyze("How did gross sales change from Q1 2025 to Q2 2025?", DEMO, OfflinePlanner()).queries[0].rows)
        with closing(DEMO.connect()) as conn:  # not through the program's own queries
            expected = [conn.execute(
                "SELECT SUM(quantity * unit_price_cents) FROM order_items JOIN orders USING (order_id) JOIN customers USING "
                "(customer_id) WHERE region = 'West' AND order_date >= ? AND order_date < ?", dates).fetchone()[0]
                for dates in (("2025-07-01", "2025-10-01"), ("2025-10-01", "2026-01-01"))]
        self.assertEqual([row[1] for row in follow(question, "only the West").queries[0].rows], expected)

    def test_on_the_page(self):
        visitor = Visitor(web.App(PORT, planner=RULES))
        _, data = visitor.ask(FIRST)

        def reply(text, data):
            talk = data["conversation"]
            answer = visitor.post({"conversation": talk["id"], "turn": talk["turn"], "reply": text,
                                   "dataset": "retail-demo", "mode": "agent"})
            return answer.status, json.loads(answer.body)

        self.assertTrue(data["conversation"]["follows"])
        _, second = reply("only the West", data)
        self.assertIn("You then asked: <strong>only the West</strong>", second["html"])
        self.assertEqual(reply("by product", data)[0], 409)  # every turn is used once
        _, third = reply("only online orders", second)
        self.assertEqual((third["outcome"], third["conversation"]["follows"]), ("clarify", True))
        _, fourth = reply("by product", third)  # the question that failed changed nothing
        self.assertIn("region “West” by product in 2025-Q3", fourth["html"])
        self.assertNotIn("online", fourth["html"])
        data = fourth
        for _ in range(MAX_FOLLOW_UPS - 3):
            _, data = reply("units", data)
            self.assertTrue(data["conversation"])
        self.assertIsNone(reply("units", data)[1]["conversation"])


class ModelTests(unittest.TestCase):
    def ask(self, question, text, reply):
        model = Scripted(reply)
        run = analyze(question, DEMO, LocalPlanner(model, INSTALLED), "agent", turns=(Turn("This was answered.", text, "answer"),))
        return run, model

    def test_the_model_reads_the_follow_up_but_no_result(self):
        plan = measure(period="2025-Q3", group_by=["product"], filters=["region: West"])
        run, model = self.ask("gross sales by region in Q3 2025", "now by product, only the West", steps(plan))
        self.assertEqual(run.outcome, "answered", run.planner_message)
        sent = model.asked[0][1]["conversation"]
        self.assertEqual([message["kind"] for message in sent], ["request", "answer", "latest reply"])
        self.assertNotIn("$", json.dumps(sent))

    def test_the_model_is_told_which_dates_count_now(self):
        for question, text, expected, left in (
            ("total sales in Q3 2025", "and Q4?", ["2025-Q4"], "total sales in"),
            ("total sales in Q3 2025", "by product", ["2025-Q3"], "total sales in Q3 2025"),
            ("units in 2024", "what about 2025", ["2025"], "units in"), ("total sales", "by product", None, "total sales"),
            ("sales in Q3 2025", "compare that with Q2 2025", ["2025-Q2", "2025-Q3"], "sales in Q3 2025"),
        ):
            with self.subTest(text, question=question):
                _, model = self.ask(question, text, steps(measure()))
                self.assertEqual(model.asked[0][1]["conversation"][-1].get("periods_now"), expected)
                self.assertEqual(model.asked[0][1]["conversation"][0]["text"], left)

    def test_follow_ups_are_explained_only_after_an_answer(self):
        """In every request, the explanation made the model drop details when it had only asked a question."""
        question, plan = "gross sales in Q3 2025", steps(measure(period="2025-Q3"))
        for asked_by, explained in (("answer", True), ("model", False), ("check", False)):
            model = Scripted(plan)
            turn = Turn("Which one?", "gross sales", asked_by)
            analyze(question, DEMO, LocalPlanner(model, INSTALLED), "agent", turns=(turn,))
            self.assertEqual("is then a follow-up" in model.asked[0][0], explained)

    def test_a_plan_that_ignores_the_follow_up_is_stopped(self):
        question = "gross sales by region in Q3 2025"
        compare = {"tool": "compare_periods", "metric": "gross_sales_cents", "prior": "2025-Q2", "current": "2025-Q3",
                   "dimensions": ["region"]}
        for text, plan in (
            ("and Q4 2025?", measure(period="2025-Q3", group_by=["region"])),
            ("how many orders?", measure(period="2025-Q3", group_by=["region"])),
            ("by product", measure(period="2025-Q3", group_by=["region"])),
            ("only the West", measure(period="2025-Q3", group_by=["region"])),
            ("compare the West with Q2 2025", compare),  # its total would be for every region
            ("top 2", measure(period="2025-Q3", group_by=["region"])),
        ):
            with self.subTest(text):
                run, _ = self.ask(question, text, steps(plan))
                self.assertEqual((run.outcome, run.queries), ("clarify", []))

    def test_a_right_plan_is_accepted(self):
        question = "gross sales by region in Q3 2025"
        for text, plan in (
            ("and Q4 2025?", measure(period="2025-Q4", group_by=["region"])),
            ("how many orders?", measure(metric="orders", period="2025-Q3", group_by=["region"])),
            ("by product", measure(period="2025-Q3", group_by=["product"])),
            ("top 2", measure(period="2025-Q3", group_by=["region"], rank="highest", top=2)),
            ("compare that with Q2 2025", {"tool": "compare_periods", "metric": "gross_sales_cents", "prior": "2025-Q2",
                                           "current": "2025-Q3", "dimensions": ["region"]}),
            ("as shares", {"tool": "share_of_sales", "metric": "gross_sales_cents", "dimension": "region", "period": "2025-Q3"}),
        ):
            with self.subTest(text):
                run, _ = self.ask(question, text, steps(plan))
                self.assertEqual(run.outcome, "answered", run.planner_message or run.message)


if __name__ == "__main__":
    unittest.main()
