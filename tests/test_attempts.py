"""The second attempt: a plan that does not fit is tried once more, and then the user is asked."""

import json
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_local import INSTALLED, Scripted, clarify, measure, refuse, steps  # noqa: E402

from datapilot.agent import ModelError, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.local_planner import LocalPlanner  # noqa: E402
from datapilot.plan import Period  # noqa: E402

QUESTION = "gross sales by region in Q3 2025"
RIGHT, WRONG = (steps(measure(period=period, group_by=["region"])) for period in ("2025-Q3", "2025-Q2"))


class AttemptTests(unittest.TestCase):
    def ask(self, *replies, question=QUESTION):
        model = Scripted(*replies)
        return analyze(question, DATASETS["retail-demo"], LocalPlanner(model, INSTALLED, attempts=2)), model

    def test_a_right_plan_needs_one_request(self):
        run, model = self.ask(RIGHT)
        self.assertEqual((run.outcome, len(model.asked)), ("answered", 1))
        self.assertNotIn("first_reply", model.asked[0][1])

    def test_a_wrong_plan_is_tried_again_by_the_model(self):
        for wrong in (WRONG, "no JSON", {"action": "analyze"}):
            with self.subTest(wrong=str(wrong)[:30]):
                run, model = self.ask(wrong, RIGHT)
                self.assertEqual((run.outcome, run.decided_by, len(model.asked)), ("answered", "model", 2), run.message)
                self.assertEqual({getattr(record.meaning, "period", None) or record.meaning.periods[0] for record in run.queries}, {Period(date(2025, 7, 1), date(2025, 10, 1))})
        first, second = (asked[1] for asked in self.ask(WRONG, RIGHT)[1].asked)
        self.assertEqual(second["conversation"], first["conversation"])
        self.assertIn("2025-Q3, but the plan uses 2025-Q2", second["first_reply"]["problem"])
        self.assertNotIn("$", json.dumps(second["first_reply"]))

    def test_after_two_wrong_plans_the_user_is_asked_and_nothing_is_calculated(self):
        for second in (WRONG, "no JSON", ModelError("no time left")):
            run, model = self.ask(WRONG, second)
            self.assertEqual((run.outcome, run.queries, run.decided_by, len(model.asked)), ("clarify", [], "check", 2))
            self.assertIn("name what you want to see", run.planner_message)
            self.assertTrue(run.rejected_material[-1].text)

    def test_a_question_to_the_user_is_asked_at_once(self):
        for question, reply in (("gross sales lately", clarify("Which period?")),
                                ("gross sales in the Wset in 2025", steps(measure(period="2025", filters=["region: West"])))):
            with self.subTest(question):
                run, model = self.ask(reply, question=question)
                self.assertEqual((run.outcome, len(model.asked)), ("clarify", 1))

    def test_a_refusal_that_asks_something_can_be_answered(self):
        asks = "That is not recorded. Would gross sales help instead?"
        for question, message, outcome in (("what about footfall in 2025", asks, "clarify"),
                                           ("what about footfall in 2025", "That is not recorded.", "refused"),
                                           ("delete all orders", asks, "refused")):
            with self.subTest(question, message=message):
                run, _ = self.ask(refuse(message), question=question)
                self.assertEqual((run.outcome, run.queries), (outcome, []))

    def test_an_unreachable_model_is_a_failure(self):
        run, model = self.ask(ModelError("gone"))
        self.assertEqual((run.outcome, len(model.asked)), ("failed", 1))


if __name__ == "__main__":
    unittest.main()
