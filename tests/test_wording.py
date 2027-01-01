"""What the local model writes must not sound like a result. Prepared texts only; no model."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from test_local import DEMO, INSTALLED, Scripted, clarify, measure, refuse, sql, steps  # noqa: E402
from test_web import PORT, Visitor  # noqa: E402

from datapilot import web  # noqa: E402
from datapilot.agent import Turn, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.local_planner import LocalPlanner  # noqa: E402
from datapilot.plan import Term, Understanding  # noqa: E402
from datapilot.report import render_html, render_text  # noqa: E402
from datapilot.said import already_settled  # noqa: E402
from datapilot.wording import stated_result  # noqa: E402

NAMES = [value for values in DEMO.dimension_values.values() for value in values]
PLAIN, TOP, LIMIT = "recent sales", "top 10 customers recently", "orders over 100 dollars recently"
CLAIMS = (  # the model's text, and what the user wrote
    ("There were 90 orders. Which period do you mean?", PLAIN),
    ("You had 42 customers. Which period do you mean?", PLAIN),
    ("Gross sales were $123.45. Which period?", PLAIN),
    ("There were90orders", PLAIN),
    ("You had42customers", PLAIN),
    ("We sold twelve units", PLAIN),
    ("You had 10 customers. Which period?", TOP),
    ("There were ten customers.", TOP),
    ("There were 10 customers, which period do you mean?", TOP),
    ("Ninety orders came in. Which period?", PLAIN),
    ("Sales doubled. Which period?", PLAIN),
    ("The West sold the most. Which period?", PLAIN),
    ("The West had the highest sales.", PLAIN),
    ("There were no orders.", PLAIN),
    ("Orders: 90. Which period?", PLAIN),
    ("90 orders, which period?", PLAIN),
    ("Did you know you had 42 customers?", PLAIN),
    ("Which period do you mean, now that you had 42 customers?", PLAIN),
    ("Sales rose 12%. Which period?", PLAIN),
    ("Sales rose twelve percent", PLAIN),
    ("There were 2024 orders. Which period?", PLAIN),
    ("The total was 2024.", PLAIN),
    ("Your sales were 2,024 units", PLAIN),
    ("You had a hundred customers", PLAIN),
    ("A dozen orders were placed", PLAIN),
    ("Orders were up last year", PLAIN),
    ("Is it right that you had 42 customers?", PLAIN),
    ("We have thousands of orders. Which period?", PLAIN),
    ("You sold over 100 dollars of goods.", LIMIT),
    ("There were orders over 100 dollars: 100 of them", LIMIT),
    ("Your top 10 customers spent the most.", TOP),
    ('You had nine\u200bty orders', PLAIN),
    ('There were \uff19\uff10 orders', PLAIN),
    ("You had twenty-five orders in March", PLAIN),
    ("In March 12 orders were placed", PLAIN),
    ("Cannot answer, because only 90 orders exist.", PLAIN),
    ("The West is the best region. Which period?", PLAIN),
    ("Which of your 42 customers do you mean?", PLAIN),
    ("Do the 90 orders include the West?", PLAIN),
    ("2025 had more orders than 2024. Which one?", PLAIN),
    ("Units sold: twelve. Which period?", PLAIN),
    ("There was one order. Which period?", PLAIN),
    ("Half of your orders came from the West", PLAIN),
    ("Sales were up by a third", PLAIN),
    ("Orders number 90", PLAIN),
    ("I count 10 customers. Which period?", TOP),
    ("Sales went up in 2025", PLAIN),
)
ALLOWED = (
    ("Which year:2024or2025?", PLAIN),
    ("Which year: 2024 or 2025?", PLAIN),
    ("Which period do you mean: the latest month, quarter or year in the data?", PLAIN),
    ("Do you want the top3products?", PLAIN),
    ("Do you want the top 3 products or the top 5?", PLAIN),
    ("Do you mean orders over 100 dollars?", LIMIT),
    ("Do you mean orders of more than 100 dollars, and for which period?", LIMIT),
    ("You asked for the top 10 customers. Which period do you mean?", TOP),
    ("Today's date is not known to me. Do you mean the latest year in the data, 2025?", PLAIN),
    ("I can show four figures at most. Which ones?", PLAIN),
    ("Costs and profit are not recorded, so a margin cannot be calculated.", PLAIN),
    ("Do you mean July 1 to September 30, 2025, or 2025-07-01 to 2025-08-31?", PLAIN),
    ("Do you want Q4 2024 or all of 2024?", PLAIN),
    ("Which two periods do you want to compare?", PLAIN),
    ("Orders do not say whether they were online. Do you want the figures without that condition?", PLAIN),
    ("I can help with the recorded orders. Which period do you mean?", PLAIN),
    ("Which one: the latest month, quarter or year?", PLAIN),
    ("The data covers 2024-01-01 to 2025-12-31. Which year would you like?", PLAIN),
    ("The latest year in the data is 2025. Do you mean that year?", PLAIN),
    ("I can only describe recorded sales.", PLAIN),
    ("Do you want the last 3 months or the first nine months of 2025?", PLAIN),
    ("Do you mean the region with the highest sales, or the one with the most orders?", PLAIN),
    ("Revenue is not recorded, only gross sales. Do you mean gross sales?", PLAIN),
    ("Do you want units sold or number of orders?", PLAIN),
    ("Did you mean the first half of 2025?", PLAIN),
    ("Do you want the 3 best products?", PLAIN),
    ("Refunds were not recorded. Would you like another figure?", PLAIN),
    ("Units means the number of items sold. Do you want that?", PLAIN),
    ("It was not clear which period you mean.", PLAIN),
    ("Which 10 customers do you mean?", TOP),
    ("Do you mean 15 March 2025 or March 1st?", PLAIN),
    ("Orders are recorded from January 2024 to December 2025.", PLAIN),
    ("Please choose one of these two.", PLAIN),
    ("Do you want sales in 2025 for the West?", PLAIN),
    ("By lately, do you mean the latest month?", PLAIN),
    ("Do you want 2025 orders or 2025 sales?", PLAIN),
)


def run_of(reply, question=PLAIN, *turns):
    return analyze(question, DATASETS["retail-demo"], LocalPlanner(Scripted(reply), INSTALLED), "agent",
                   turns=tuple(Turn(asked, said, understood=Understanding("", missing=missing)) for asked, said, missing in turns))


class WordingTests(unittest.TestCase):
    def test_claims_are_found(self):
        for text, said in CLAIMS:
            with self.subTest(text):
                self.assertTrue(stated_result(text, [said], NAMES))

    def test_ordinary_questions_and_reasons_are_not(self):
        for text, said in ALLOWED:
            with self.subTest(text):
                self.assertEqual(stated_result(text, [said], NAMES), "")

    def test_a_number_that_looks_like_a_year_is_a_date_only_in_words_about_time(self):
        """Amounts and counts around the limits of what can be a year, as a question and as a refusal."""
        for number in (999, 1899, 1900, 1999, 2000, 2023, 2024, 2025, 2099, 2100):
            for form in ("Sales: ${}. Which period?", "Sales:${}", "Sales: {} dollars.", "Sales: USD{}", "Sales: €{}", "In 2025, sales of ${}.", "Orders: {}. Which period?",
                         "Orders last year: {}. Which region?", "Customers: {}", "There were{}orders.", "The total was {}.", "Is the number of orders {}?", "{} orders. Which period?",
                         "Which period do you mean, orders: {}?", "Number of orders = {}", "Orders\n{}\nWhich period?"):
                text = form.format(number)
                for reply in (clarify, refuse):
                    with self.subTest(text, reply=reply.__name__):
                        run = run_of(reply(text))
                        self.assertEqual((run.outcome, run.planner_message, run.queries, run.claims), ("failed", "", [], []))
                        self.assertEqual(run.rejected_material[0].text, text)
                        self.assertNotIn(text, render_html(run))
        for early, late in ((2024, 2025), (1999, 2000)):
            for form in ("Which year: {} or {}?", "Which year do you want for sales: {} or {}?", "The data covers {} to {}. Which year?", "Do you want {} orders or {} orders?",
                         "Do you mean Q4 {} or March {}?", "Do you mean {}-07-01 to {}-09-30?", "I have data for {} and {}. Which year?", "Please choose {} or {}."):
                text = form.format(early, late)
                self.assertEqual(run_of(clarify(text)).planner_message, text)

    def test_a_limit_of_the_user_may_look_like_a_year(self):
        for number in (1900, 2025, 2100):
            question, text = f"orders over ${number} recently", f"Do you mean orders over ${number}?"
            self.assertEqual(run_of(clarify(text), question).planner_message, text)
            self.assertEqual(run_of(clarify(f"Orders: {number}. Which period?"), question).outcome, "failed")
        self.assertEqual(run_of(clarify("Sales: over $2025. Which region?"), "sales in 2025").outcome, "failed")
        self.assertEqual(run_of(clarify("I can show the 2024 orders. Which region?"), "orders in 2024").outcome, "clarify")

    def test_a_repeated_request_may_sound_like_a_result(self):
        for text, said in (("which region sold the most units in 2025", PLAIN), ("why gross sales grew from Q1 2024 to Q2 2024", PLAIN),
                           ("the 2 products with the fewest units in the South", "Which 2 products had the fewest units?"),
                           ("sales in the first nine months of 2025", PLAIN), ("orders over 100 dollars", LIMIT)):
            self.assertEqual(stated_result(text, [said], NAMES, message=False), "", text)
        for text in ("There were 90 orders", "You had 42 customers", "there were no orders", "sales of $500"):
            self.assertTrue(stated_result(text, [PLAIN], NAMES, message=False), text)

    def test_neither_a_question_nor_a_refusal_shows_a_claim(self):
        """Through the page's server: the answer, the report and the trace."""
        for reply in (clarify, refuse):
            for text, said in CLAIMS:
                with self.subTest(text, reply=reply.__name__):
                    model = Scripted(reply(text))
                    visitor = Visitor(web.App(PORT, planner=web.local_page("test:1b", lambda: LocalPlanner(model, INSTALLED), 135)))
                    data = visitor.ask(said)[1]
                    trace = json.loads(visitor.get(data["downloads"]["trace.json"]).body)
                    report = visitor.get(data["downloads"]["report.html"]).body.decode()
                    self.assertEqual((data["outcome"], trace["planner_message"], trace["queries"], trace["claims"]), ("failed", "", [], []))
                    self.assertEqual(trace["rejected_material"][0]["text"], text)
                    self.assertIn("nothing has been calculated", trace["message"])
                    for page in (data["html"], report):
                        self.assertNotIn(text[:12], page)
                        self.assertIn("nothing has been calculated", page)
                    self.assertEqual(len(model.asked), 1)  # no second try

    def test_allowed_text_is_shown_unchanged(self):
        for reply in (clarify, refuse):
            for text, said in ALLOWED:
                outcome = "refused" if reply is refuse and not text.endswith("?") else "clarify"  # a question can be answered
                run = run_of(reply(text), said)
                self.assertEqual((run.outcome, run.planner_message, run.rejected_material), (outcome, text, ()))

    def test_a_claim_does_not_end_the_conversation(self):
        model = Scripted(clarify(periods={"recent": "unclear"}), clarify("There were 90 orders. Which year?"), steps(measure(period="2025")))
        visitor = Visitor(web.App(PORT, planner=web.local_page("test:1b", lambda: LocalPlanner(model, INSTALLED), 135)))
        data = visitor.ask(PLAIN)[1]
        for text, outcome in (("hello", "failed"), ("2025", "answered")):
            talk = data["conversation"]
            data = json.loads(visitor.post({"conversation": talk["id"], "turn": talk["turn"], "reply": text,
                                            "dataset": "retail-demo", "mode": "agent"}).body)
            self.assertEqual(data["outcome"], outcome)
            self.assertNotIn("90 orders", data["html"])
        self.assertNotIn("90 orders", json.dumps(model.asked[-1][1]))  # and the model never gets it back

    def test_the_understanding_shows_no_claim_either(self):
        claim = "You had 42 customers"
        for changes in ({"reading": claim}, {"periods": {claim: "unclear"}}, {"measures": {claim: "units"}},
                        {"groups": {claim: "month"}}, {"cannot_cover": claim}):
            for reply, outcome in ((clarify("Which period?", **changes), "clarify"), (refuse(**changes), "refused")):
                with self.subTest(changes, outcome=outcome):
                    run = run_of(reply)
                    self.assertEqual((run.outcome, run.rejected_material[0].text), (outcome, claim))
                    for page in (render_html(run), render_text(run)):
                        self.assertNotIn("42 customers", page)
        # The user's own words are repeated as they are.
        run = run_of(clarify(reading=claim), claim + " recently")
        self.assertIn(claim, run.understood.reading)

    def test_a_plan_is_still_run_without_such_a_text(self):
        run = run_of(steps(measure(period="2025"), reading="sales in 2025, which were $5"), "sales in 2025")
        self.assertEqual((run.outcome, run.rejected_material[0].text), ("answered", "sales in 2025, which were $5"))
        self.assertNotIn("$5<", render_html(run))
        query = "SELECT COUNT(*) AS n FROM orders WHERE order_date >= '2025-01-01' AND order_date < '2026-01-01'"
        run = run_of(steps({**sql(query), "purpose": "There were 90 orders"}), "anything unusual in 2025")
        self.assertNotIn("90 orders", render_html(run))


class AskedAgainTests(unittest.TestCase):
    """A question that a reply has surely answered is not shown once more."""

    def words(self, missing, question, *turns):
        return already_settled(question, tuple(Turn(asked, reply) for asked, reply in turns), DEMO, Understanding("", missing=missing))

    def test_a_sure_answer_is_recognized(self):
        when = "Which period do you mean?"
        for reply in ("Use the newest year in the dataset, and keep Furniture and West.", "year", "Q4 2025", "let's take December 2025",
                      "2024, not 2025"):
            self.assertEqual(self.words("period", "recent West sales", (when, reply)), reply)
        self.assertEqual(self.words("period", "recent revenue", (when, "gross sales"), (when, "2025")), "2025")
        self.assertEqual(self.words("period", "recent revenue", (when, "2025"), ("Do you mean gross sales?", "yes")), "2025")
        self.assertEqual(self.words("measure", "revenue in 2025", ("Do you mean gross sales?", "gross sales please")), "gross sales please")

    def test_any_doubt_lets_the_model_ask(self):
        when = "Which period do you mean?"
        for reply in ("hello", "gross sales", "last year", "recently", "2024 or 2025", "maybe 2025", "2025?", "not 2025", "I am not sure",
                      "which years are there", "the final year on the books", "the summer of 2025", "2024 and 2025"):
            self.assertEqual(self.words("period", "recent sales", (when, reply)), "", reply)
        self.assertEqual(self.words("period", "recent sales"), "")  # the first question
        self.assertEqual(self.words("period", "How did sales change recently?", (when, "2025")), "")  # a change needs two
        self.assertEqual(self.words("period", "recent sales", ("Do you mean gross sales?", "gross sales of 2025")), "")  # not asked yet
        self.assertEqual(self.words("grouping", "recent sales", (when, "2025")), "")
        for reply in ("sales and orders", "hello", "gross sales or units"):
            self.assertEqual(self.words("measure", "revenue in 2025", ("Do you mean gross sales?", reply)), "", reply)

    def test_it_ends_with_a_way_out_and_no_plan(self):
        question, when = "recent West sales", "Which period do you mean?"
        model = Scripted(clarify(when, periods={"recent": "unclear"}), clarify("Which period would you like?", periods={"recent": "unclear"}))
        visitor = Visitor(web.App(PORT, planner=web.local_page("test:1b", lambda: LocalPlanner(model, INSTALLED), 135)))
        talk = visitor.ask(question)[1]["conversation"]
        data = json.loads(visitor.post({"conversation": talk["id"], "turn": talk["turn"], "reply": "the newest year",
                                        "dataset": "retail-demo", "mode": "agent"}).body)
        trace = json.loads(visitor.get(data["downloads"]["trace.json"]).body)
        self.assertEqual((data["outcome"], data["conversation"], trace["queries"], trace["claims"], trace["decided_by"], len(model.asked)),
                         ("refused", None, [], [], "check", 2))
        self.assertIn("You already replied", data["html"])
        self.assertNotIn("Which period would you like?", data["html"])
        self.assertIn("one sentence", data["next_step"])
        self.assertEqual(trace["rejected_material"][0]["text"], "Which period would you like?")

    def test_what_a_reply_settled_is_shown_with_its_source(self):
        when = "Which period do you mean?"
        run = run_of(steps(measure(period="2025"), periods={"newest year": "latest_year"}, settled={"newest year": "period", "lately": "measure"}),
                     "recent sales", (when, "the newest year", "period"))
        self.assertEqual(run.understood.settled, (Term("newest year", "period"),))  # "lately" is not in the reply
        page = render_text(run)
        self.assertIn("Settled by your latest reply: period, “newest year”", page)
        self.assertIn("“newest year” (your reply 1) means latest year", page)
        for wrong in ("x", [{"words": "a"}], [{"words": "a", "detail": "x"}], ["a"], [{"words": "a", "detail": "period"}] * 6):
            self.assertEqual(run_of({**clarify(), "settled": wrong}).outcome, "failed")


if __name__ == "__main__":
    unittest.main()
