"""Conversations with the local model: what it is told, what it may plan, and who may reply.

The model's replies are prepared, so these tests say nothing about how well a real model understands.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from test_local import DEMO, INSTALLED, Scripted, clarify, compare, measure, refuse, sql, steps  # noqa: E402
from test_web import PORT, Visitor  # noqa: E402

from stand_in import RULES  # noqa: E402
from datapilot import web  # noqa: E402
from datapilot.agent import ModelError, Turn, analyze  # noqa: E402
from datapilot.conversation import MAX_MODEL_CALLS, MAX_REPLIES, MAX_REPLY_CHARS  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.local_model import LocalModelUnavailable  # noqa: E402
from datapilot.report import render_html  # noqa: E402
from datapilot.local_model import MAX_PROMPT_BYTES  # noqa: E402
from datapilot.local_planner import MAX_PAYLOAD_BYTES, LocalPlanner, _payload, _rules, _schema  # noqa: E402

MATRIX = json.loads((ROOT / "eval/dialogue_dev_cases.json").read_text())
WHICH = "Which period do you mean?"


def prepared(model):
    """A reply of the matrix in the form that a model must give."""
    terms = model["understood"]
    if model["action"] == "analyze":
        return steps(*model["steps"], **terms)
    return (clarify if model["action"] == "clarify" else refuse)(
        model["message"], **terms, **({"missing": model["missing"]} if "missing" in model else {}))


def sent(question, *turns):
    """The messages as the model must get them: whole, in order, and each marked with what it is."""
    messages = [{"from": "user", "kind": "request", "text": question}]
    for number, (asked, reply) in enumerate(turns, 1):
        messages += [{"from": "DataPilot", "kind": "question", "text": asked},
                     {"from": "user", "kind": "latest reply" if number == len(turns) else "earlier reply", "text": reply}]
    return messages


def plain_messages(asked):
    """The messages without what our own code knows about their words; that has its own test."""
    return [{key: value for key, value in message.items() if key != "known"} for message in asked[1]["conversation"]]


class MatrixTests(unittest.TestCase):
    """Every case of the fixed DEV matrix, through the same path as the page."""

    def run_turn(self, case, number, reply, turns):
        model = Scripted(reply)
        run = analyze(case["turns"][0]["user"], DATASETS["retail-demo"], LocalPlanner(model, INSTALLED), "agent", turns=turns)
        expected = sent(case["turns"][0]["user"], *((turn.asked, turn.reply) for turn in turns))
        self.assertEqual([plain_messages(asked) for asked in model.asked], [expected])  # once, whole and in order
        return run

    def test_there_are_enough_different_cases(self):
        self.assertGreaterEqual(len(MATRIX["cases"]), 16)

    def test_every_turn_goes_to_the_model_and_every_condition_stays(self):
        for case in MATRIX["cases"]:
            turns = ()
            for number, turn in enumerate(case["turns"]):
                if turns or number:
                    turns = (*turns, Turn(asked, turn["user"]))
                for wrong in turn["wrong_plans"]:
                    with self.subTest(case["id"], turn=number, wrong=wrong):
                        run = self.run_turn(case, number, steps(*wrong), turns)
                        self.assertIn(run.outcome, ("clarify", "refused"), run.claims)
                        self.assertEqual((run.queries, run.claims, run.decided_by), ([], [], "check"))
                for stale in turn.get("stale", ()):  # asking once more for what this reply settled
                    with self.subTest(case["id"], turn=number, stale=stale["message"]):
                        run = self.run_turn(case, number, prepared(stale), turns)
                        self.assertEqual((run.outcome, run.decided_by, run.queries, run.claims), ("refused", "check", [], []))
                        self.assertIn("start a new question", run.planner_message)
                        self.assertNotIn(stale["message"], run.planner_message)
                        self.assertEqual(run.rejected_material[0].text, stale["message"])
                with self.subTest(case["id"], turn=number):
                    run = self.run_turn(case, number, prepared(turn["model"]), turns)
                    self.assertEqual(run.outcome, turn["outcome"], run.planner_message or run.message)
                    self.assertEqual(bool(run.queries), run.outcome == "answered")
                    asked = run.planner_message
            if run.outcome == "answered":
                with self.subTest(case["id"], part="result"):
                    self.check_result(case, run)

    def check_result(self, case, run):
        kept, meanings = case["must_keep"], [record.meaning for record in run.queries]
        measures = {getattr(m, "metric", "gross_sales_cents") for m in meanings}
        periods = {p.label for m in meanings for p in (*getattr(m, "periods", ()), *(
            q for q in (getattr(m, "period", None), getattr(m, "prior", None), getattr(m, "current", None)) if q))}
        groups = {g for m in meanings for g in (*getattr(m, "groups", ()), getattr(m, "dimension", "")) if g}
        self.assertEqual((measures, periods), (set(kept["measures"]), set(kept["periods"])))
        self.assertLessEqual(set(kept["groups"]), groups)
        for meaning in meanings:
            filters = {f"{d}: {value}" for d, value in getattr(meaning, "filters", ())}
            self.assertEqual(filters, set(kept["filters"]))
        shown = [row for record in run.queries for row in record.rows]
        with closing(DATASETS["retail-demo"].connect()) as separate:  # not through the program's own queries
            for query in case["truth"]:
                for row in separate.execute(query):
                    self.assertTrue(any(all(value in other for value in row) for other in shown), (query, row, shown))


def plan_of(question, reply, *turns, mode="agent"):
    model = Scripted(reply)
    return analyze(question, DATASETS["retail-demo"], LocalPlanner(model, INSTALLED), mode,
                   turns=tuple(Turn(asked, said) for asked, said in turns))


class UnderstandingTests(unittest.TestCase):
    def test_what_the_model_is_told(self):
        payload = _payload("recent sales", (Turn(WHICH, "year"),), DEMO)
        self.assertEqual(payload["dataset"]["name"], "retail-demo")
        self.assertEqual(payload["dataset"]["version"], DATASETS["retail-demo"].version)
        self.assertEqual(payload["dataset"]["dates_covered"], ["2024-01-01", "2025-12-31"])
        self.assertIn("West", payload["dataset"]["known_names"]["region"])
        self.assertIn("gross_sales", payload["dataset"]["definitions"][0])
        rules = _rules("agent", DEMO)
        for case in MATRIX["cases"]:  # no case is an example
            self.assertNotIn(case["turns"][0]["user"], rules)

    def test_certain_words_are_explained_to_the_model(self):
        for text, known in (("recent year sales", {"recent year": "2025"}), ("monthly sales in 2025", {"2025": "2025", "monthly": "split by month"}),
                            ("orders by region for Q3 2025", {"Q3 2025": "2025-Q3", "by region": "split by region"}), ("top 5 products by units", {"top 5": "rank highest, top 5"}), ("worst 3 regions", {"worst 3": "rank lowest, top 3"}), ("recent sales", None), ("sales last year", None)):
            (message,) = _payload(text, (), DEMO)["conversation"]
            self.assertEqual((message["text"], message.get("known")), (text, known))

    def test_a_forecast_is_refused_also_if_the_model_asks(self):
        run = plan_of("How much will we sell next year?", clarify("Which period would you like?"))
        self.assertEqual((run.outcome, run.decided_by, run.queries), ("refused", "check", []))
        self.assertIn("does not forecast", run.planner_message)

    def test_a_typing_mistake_in_a_name_is_asked_about(self):
        question, plan = "orders in the Wset in 2025", steps(measure(metric="orders", period="2025", filters=["region: West"]))
        run = plan_of(question, plan)
        self.assertEqual((run.outcome, run.queries, run.ask.choices), ("clarify", [], ("Yes", "No")))
        self.assertIn("Do you mean West?", run.planner_message)
        self.assertEqual(plan_of(question, plan, (run.planner_message, "yes")).outcome, "answered")
        self.assertNotIn("Do you mean", plan_of("orders in 2025", plan).planner_message)

    def test_a_drop_in_sales_is_no_request_to_drop_something(self):
        for question in ("why did sales drop in Q4 2025 compared with Q3?", "the drop in Q4 2025 sales from Q3 2025"):
            run = plan_of(question, steps(compare("2025-Q3", "2025-Q4")))
            self.assertEqual(run.outcome, "answered", run.planner_message)
        turns = (WHICH, "2024 and 2025"), ("Both years?", "drop 2024")
        self.assertEqual(plan_of("recent sales", steps(measure(period="2025")), *turns).outcome, "answered")
        self.assertEqual(plan_of("recent sales", steps(measure(period="2024")), *turns).queries, [])

    def test_a_date_read_as_a_group_does_not_stop_a_right_plan(self):
        plan = measure(metric="orders", period="2025")
        self.assertEqual(plan_of("orders in 2025", steps(plan, groups={"in 2025": "month"})).outcome, "answered")
        self.assertEqual(plan_of("orders by month in 2025", steps(plan, groups={"in 2025": "month"})).queries, [])

    def test_revenue_is_asked_about_and_not_refused(self):
        refusal = refuse("Revenue is not recorded.", cannot_cover="revenue", measures={"revenue": "not_recorded"})
        run = plan_of("revenue in 2025 by region", refusal)
        self.assertEqual((run.outcome, run.decided_by), ("clarify", "check"))
        for asked in (run.planner_message, "Do you mean gross sales (the money earned) or something else by revenue?"):
            run = plan_of("revenue in 2025 by region", steps(measure(period="2025", group_by=["region"])), (asked, "yes"))
            self.assertEqual(run.outcome, "answered", asked)
        self.assertEqual(plan_of("profit in 2025", refuse("Profit is not recorded.", cannot_cover="profit")).outcome, "refused")

    def test_a_reading_that_contradicts_the_user_or_the_plan_is_stopped(self):
        good = measure(period="2025", filters=["region: West"])
        question = "sales in the West in 2025"
        self.assertEqual(plan_of(question, steps(good)).outcome, "answered")
        for change in ({"reading": "sales in the East in 2025"}, {"reading": "sales in the West in 2024"},
                       {"measures": {"sales": "orders"}}, {"periods": {"2025": "2024"}}, {"filters": ["region: East"]},
                       {"filters": []}, {"groups": {"by month": "month"}}, {"measures": {"sales": "gross_sales_cents", "x": "units"}}):
            with self.subTest(change):
                run = plan_of(question, steps(good, **change))
                self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
        # Repeating what the data covers is no contradiction.
        for reading in ("sales in the West in 2025. The data covers 2024-01-01 to 2025-12-31",
                        "sales in the West in 2025, where the regions are Central, East, North, South and West"):
            self.assertEqual(plan_of(question, steps(good, reading=reading)).outcome, "answered", reading)
        # A reading that agrees with a wrong plan does not help it either.
        run = plan_of(question, steps(measure(period="2024", filters=["region: East"]), reading="sales in the East in 2024"))
        self.assertEqual((run.outcome, run.queries), ("clarify", []))

    def test_unfamiliar_dates_need_the_users_own_words(self):
        question = "units over the final twelve months of the books"
        for words, means, outcome in (
            ("final twelve months", "latest_year", "answered"), ("the final year", "latest_year", "clarify"),  # not written
            ("units", "latest_year", "clarify"), ("the books", "latest_year", "clarify"), ("p", "latest_year", "clarify"),
        ):
            with self.subTest(words):
                run = plan_of(question, steps(measure(metric="units", period=means), periods={words: means}))
                self.assertEqual((run.outcome, bool(run.queries)), (outcome, outcome == "answered"))
        run = plan_of(question, steps(measure(metric="units", period="latest_year"), periods={"final twelve months": "latest_year"}))
        self.assertIn("“final twelve months” as 2025 (2025-01-01 to 2025-12-31)", run.interpretation[0])

    def test_a_quoted_unit_must_have_that_length(self):
        for reply, words, means, outcome in (
            ("that whole closing year of yours", "closing year", "latest_year", "answered"),
            ("that whole closing year of yours", "closing year", "latest_quarter", "clarify"),
            ("you choose", "you choose", "latest_year", "clarify"), ("gross sales", "gross sales", "latest_year", "clarify"),
            ("the weather is nice", "recent", "latest_year", "clarify"),
        ):
            with self.subTest(reply, means=means):
                run = plan_of("recent sales", steps(measure(period=means), periods={words: means}), (WHICH, reply))
                self.assertEqual((run.outcome, bool(run.queries)), (outcome, outcome == "answered"))

    def test_part_of_a_year_is_not_the_whole_year(self):
        question = "sales in the summer of 2025"
        run = plan_of(question, steps(measure(period="2025")))
        self.assertEqual((run.outcome, run.queries), ("clarify", []))
        summer = "2025-06-01 to 2025-08-31"
        run = plan_of(question, steps(measure(period=summer), periods={"summer of 2025": summer}))
        self.assertEqual(run.outcome, "answered")
        self.assertIn("could not check that wording", " ".join(run.interpretation))

    def test_partly_covered_calendars(self):
        for dataset, words, means, label, partial in (
            ("retail-fixture", "the newest year you have", "latest_year", "2026", True),
            ("retail-fixture", "latest month", "latest_month", "2026-01", True),
            ("retail-fixture", "latest quarter", "latest_quarter", "2025-Q4", False),
            ("retail-demo", "latest complete month", "latest_complete_month", "2025-12", False),
        ):
            with self.subTest(words, dataset=dataset):
                model = Scripted(steps(measure(period=means)))
                run = analyze("recent sales", DATASETS[dataset], LocalPlanner(model, INSTALLED), "agent", turns=(Turn(WHICH, words),))
                self.assertEqual(run.outcome, "answered")
                self.assertEqual([p.label for p in run.queries[0].meaning.periods], [label])
                self.assertEqual("covers only part" in " ".join(run.interpretation), partial)

    def test_corrections_need_the_new_value(self):
        for reply, good, *wrong in (
            ("2024 instead", "2024", "2025"), ("not 2025 but 2024", "2024", "2025"), ("sorry, I meant Q1 2025", "2025-Q1", "2025"),
            ("yes", "2025", "2024"), ("only Q3 2024", "2024-Q3", "2025"), ("change it to 2024", "2024", "2025"),
        ):
            for period, outcome in ((good, "answered"), *((w, "clarify") for w in wrong)):
                with self.subTest(reply, period=period):
                    run = plan_of("revenue in 2025", steps(measure(period=period)), ("Do you mean gross sales?", reply),
                                  ("Do you mean gross sales?", "yes"))
                    self.assertEqual((run.outcome, bool(run.queries)), (outcome, outcome == "answered"), run.planner_message)

    def test_a_different_date_without_a_correction_is_asked_about(self):
        for period in ("2024", "2025"):
            run = plan_of("revenue in 2025", steps(measure(period=period)), ("Do you mean gross sales?", "gross sales of 2024"))
            self.assertEqual((run.outcome, run.queries), ("clarify", []))

    def test_long_conversations_are_refused_and_never_cut(self):
        turns = [("Which? " + "ü" * 290, "é" * 300)] * 5
        run = plan_of("recent sales " + "ö" * 900, steps(measure()), *turns)
        self.assertEqual((run.outcome, run.usage["model_calls"], run.decided_by), ("refused", 0, "check"))
        self.assertIn("start a new", run.planner_message)
        # The longest conversation in ordinary text fits, also into the model's own limit.
        payload = _payload("x" * 1000, [Turn("y" * 300, "z" * 300)] * MAX_REPLIES, DEMO)
        text = json.dumps(payload, ensure_ascii=False)
        self.assertLess(len(json.dumps(text)), MAX_PAYLOAD_BYTES)
        for mode in ("agent", "direct"):
            whole = len(json.dumps(_rules(mode, DEMO, follows=True))) + len(json.dumps(_schema(mode, DEMO))) + MAX_PAYLOAD_BYTES
            self.assertLess(whole + 500, MAX_PROMPT_BYTES)


class TalkTests(unittest.TestCase):
    """The whole path through the page's server, with prepared model replies."""

    def setUp(self):
        self.now, self.model = 1000.0, Scripted()
        self.unavailable = False

        def make():
            if self.unavailable:
                raise LocalModelUnavailable("the local model is not running")
            return LocalPlanner(self.model, INSTALLED)

        self.app = web.App(PORT, clock=lambda: self.now, planner=web.local_page("test:1b", make, 135))
        self.visitor = Visitor(self.app)

    def start(self, question="recent sales", reply=None, visitor=None, **options):
        self.model.replies.insert(0, reply or clarify(WHICH, periods={"recent": "unclear"}))
        status, data = (visitor or self.visitor).ask(question, **options)
        self.assertEqual(status, 200)
        return data

    def reply(self, data, text, visitor=None, **changes):
        talk = data["conversation"]
        response = (visitor or self.visitor).post({"conversation": talk["id"], "turn": talk["turn"], "reply": text,
                                                   "dataset": "retail-demo", "mode": "agent", **changes})
        return response.status, json.loads(response.body)

    def trace(self, data):
        return json.loads(self.visitor.get(data["downloads"]["trace.json"]).body)

    def test_recent_sales_then_year(self):
        first = self.start()
        self.assertEqual((first["outcome"], first["conversation"]["choices"]), ("clarify", []))
        self.assertNotIn("$", first["html"])
        self.assertIn(f"The model asks: {WHICH}", first["html"])
        self.assertEqual((self.trace(first)["queries"], len(self.model.asked)), ([], 1))
        self.model.replies = [steps(measure(period="latest_year"))]
        status, data = self.reply(first, "year")
        self.assertEqual((status, data["outcome"], data["conversation"]["follows"]), (200, "answered", True))
        self.assertEqual(self.model.asked[1][1]["conversation"], sent("recent sales", (WHICH, "year")))
        trace = self.trace(data)
        self.assertEqual((trace["trace_version"], trace["question"], trace["decided_by"]), (7, "recent sales", "model"))
        (turn,) = trace["conversation"]
        self.assertEqual((turn["asked"], turn["reply"], turn["asked_by"]), (WHICH, "year", "model"))
        self.assertEqual(turn["understood"]["periods"], [{"words": "recent", "means": "unclear"}])
        self.assertEqual(trace["understood"]["periods"][0]["means"], "latest_year")
        self.assertIn("2025-01-01 to 2025-12-31", " ".join(trace["interpretation"]))
        self.assertEqual((trace["usage"]["model_calls"], trace["conversation_usage"]["model_calls"]), (1, 2))
        report = self.visitor.get(data["downloads"]["report.html"]).body.decode()
        for page in (data["html"], report):
            for part in ("$300,559.35", "recent sales", "You replied: <strong>year</strong>", "The model asked",
                         "What the model understood (not verified)", "Model requests in this conversation: 2"):
                self.assertIn(part, page)

    def test_our_own_questions_are_marked_as_ours(self):
        first = self.start(reply=steps(measure(period="latest_year")))  # the model guesses
        self.assertEqual(first["outcome"], "clarify")
        self.assertIn("own check asks", first["html"])
        self.assertNotIn("The model asks", first["html"])
        self.assertEqual(first["conversation"]["choices"], ["Latest month", "Latest quarter", "Latest year"])
        self.model.replies = [steps(measure(period="latest_year"))]
        _, data = self.reply(first, "Latest year")  # a button is read by the model like any reply
        self.assertEqual((data["outcome"], len(self.model.asked)), ("answered", 2))
        self.assertEqual(self.trace(data)["conversation"][0]["asked_by"], "check")

    def test_the_year_before_is_bound_after_a_reply(self):
        """The relation counts from the period that the reply names."""
        for prior, outcome, queries in (("2024", "answered", 1), ("2024-Q4", "clarify", 0)):
            with self.subTest(prior):
                first = self.start("Compare recent sales with the year before")
                self.model.replies = [steps(compare(prior, "2025"))]
                _, data = self.reply(first, "year")
                trace = self.trace(data)
                self.assertEqual((data["outcome"], len(trace["queries"]), len(trace["claims"]) > 0), (outcome, queries, queries == 1))
                self.assertEqual("a decrease of $16,296.65 (5.1%)" in data["html"], queries == 1)
                self.assertNotIn("265.9%", data["html"])

    def test_text_is_escaped_everywhere(self):
        evil = "<img src=x onerror=alert(1)>"
        first = self.start(evil, clarify(f"Which {evil}?", periods={evil: "unclear"}, reading=evil))
        self.model.replies = [clarify(f"Again {evil}?", reading=evil)]
        _, data = self.reply(first, evil)
        report = self.visitor.get(data["downloads"]["report.html"]).body.decode()
        for page in (first["html"], data["html"], report):
            self.assertNotIn("<img", page)
            self.assertIn("&lt;img", page)

    def test_a_turn_counts_once_and_only_in_its_session(self):
        first = self.start()
        stranger = Visitor(self.app)
        self.assertEqual(self.reply(first, "year", stranger)[0], 409)
        self.model.replies = [clarify("Sorry, which period?")]
        _, second = self.reply(first, "hello")
        self.assertEqual(second["conversation"]["turn"], 2)
        for old in (first, {"conversation": {"id": "x" * 22, "turn": 1}}, {"conversation": {**second["conversation"], "turn": 3}}):
            status, error = self.reply(old, "year")
            self.assertEqual((status, list(error)), (409, ["error"]))
            self.assertNotIn("recent", error["error"])
        self.assertEqual(len(self.model.asked), 2)  # none of these reached the model
        self.model.replies = [steps(measure(period="2025"))]
        self.assertEqual(self.reply(second, "year")[1]["outcome"], "answered")
        self.assertEqual(self.reply(second, "year")[0], 409)  # it is over

    def test_two_tabs_keep_their_own_conversations(self):
        one, two = self.start("recent sales"), self.start("recent orders")
        self.model.replies = [steps(measure(period="2025")), steps(measure(period="2024", metric="orders"))]
        self.assertEqual(self.reply(one, "year")[1]["outcome"], "answered")
        self.assertEqual(self.reply(two, "2024")[1]["outcome"], "answered")
        said = [[m["text"] for m in asked[1]["conversation"]] for asked in self.model.asked[2:]]
        self.assertEqual(said, [["recent sales", WHICH, "year"], ["recent orders", WHICH, "2024"]])

    def test_old_conversations_are_dropped(self):
        first = self.start()
        self.now += web.CONVERSATION_SECONDS + 1
        self.assertEqual(self.reply(first, "year")[0], 409)
        first = self.start()
        for _ in range(web.MAX_CONVERSATIONS):
            self.start()
        self.assertEqual(self.reply(first, "year")[0], 409)

    def test_another_dataset_or_style_ends_it(self):
        for change in ({"dataset": "retail-fixture"}, {"mode": "direct"}):
            first = self.start()
            self.assertEqual(self.reply(first, "year", **change)[0], 409)
            self.assertEqual(self.reply(first, "year")[0], 409)

    def test_a_refusal_ends_it_without_a_query(self):
        first = self.start()
        self.model.replies = [refuse("I can only read data.")]
        _, data = self.reply(first, "delete all orders")
        self.assertEqual((data["outcome"], data["conversation"], self.trace(data)["queries"]), ("refused", None, []))
        self.assertEqual(self.reply(first, "year")[0], 409)

    def test_the_number_of_replies_is_limited(self):
        data = self.start()
        for left in range(MAX_REPLIES - 1, 0, -1):
            self.model.replies = [clarify()]
            _, data = self.reply(data, "hello")
            self.assertEqual(data["conversation"]["replies_left"], left)
        self.model.replies = [clarify()]
        _, data = self.reply(data, "hello")
        self.assertIsNone(data["conversation"])
        self.assertIn("limit", data["next_step"])
        self.assertEqual(len(self.model.asked), MAX_REPLIES + 1)

    def waiting(self):
        return next(iter(self.app._sessions[next(iter(self.app._sessions))].waiting.values()))

    def spend(self, calls):
        session = self.app._sessions[next(iter(self.app._sessions))]
        talk = self.waiting()
        object.__setattr__(session.waiting[talk.conversation_id], "usage", (("model_calls", calls),))

    def test_the_model_calls_are_limited_before_they_are_sent(self):
        """A correction of SQL uses the same allowance, and the first one too many is never sent."""
        wrong = "SELECT COUNT(*) AS n FROM orders WHERE order_day >= '2025-01-01' AND order_day < '2026-01-01'"
        for spent, sent, outcome in ((MAX_MODEL_CALLS - 1, 1, "failed"), (MAX_MODEL_CALLS - 2, 2, "answered")):
            with self.subTest(spent=spent):
                first = self.start("anything unusual recently")
                self.spend(spent)
                before = len(self.model.asked)
                self.model.replies = [steps(sql(wrong)), {"sql": wrong.replace("order_day", "order_date")}]
                _, data = self.reply(first, "year")
                self.assertEqual((len(self.model.asked) - before, data["outcome"], bool(data["conversation"])),
                                 (sent, outcome, outcome == "answered"))
                self.assertEqual(self.trace(data)["conversation_usage"]["model_calls"], spent + sent)
                self.model.replies = []

    def test_one_message_has_its_own_limit(self):
        wrong = "SELECT COUNT(*) AS n FROM orders WHERE order_day >= '2025-01-01' AND order_day < '2026-01-01'"
        model = Scripted(steps(sql(wrong)), *[{"sql": wrong + " " * i} for i in range(1, 9)])
        planner = LocalPlanner(model, INSTALLED)
        planner.requests_allowed = 99
        analyze("anything in 2025", DATASETS["retail-demo"], planner, "agent")
        self.assertEqual(len(model.asked), 3)
        planner.requests_allowed = 0
        run = analyze("sales in 2025", DATASETS["retail-demo"], planner, "agent")
        self.assertEqual((run.outcome, len(model.asked), run.usage["model_calls"]), ("failed", 3, 0))

    def test_a_failure_keeps_the_conversation_and_counts(self):
        first = self.start("recent West sales")
        self.unavailable = True
        status, error = self.reply(first, "year")
        self.assertEqual((status, list(error)), (503, ["error"]))  # and no answer from the rules
        self.unavailable = False
        for problem in (ModelError("it stopped"), "not JSON", steps()):
            self.model.replies = [problem]
            _, failed = self.reply(first, "year")
            self.assertEqual((failed["outcome"], self.trace(failed)["queries"]), ("failed", []))
            self.assertIn("kept", failed["next_step"])
            first = failed
        self.assertEqual((first["conversation"]["turn"], first["conversation"]["replies_left"]), (4, 2))
        self.model.replies = [steps(measure(period="2025", filters=["region: West"]))]
        _, data = self.reply(first, "year")
        self.assertEqual((data["outcome"], self.trace(data)["conversation_usage"]["model_calls"]), ("answered", 5))
        self.assertEqual(len(self.model.asked[-1][1]["conversation"]), 3)  # failed replies are not repeated

    def test_failures_cannot_go_on_for_ever(self):
        data = self.start()
        self.model.replies = [ModelError("it stopped")] * 20
        while data["conversation"]:
            _, data = self.reply(data, "year")
        self.assertEqual(len(self.model.asked), MAX_REPLIES + 1)
        self.assertIn("limit", data["next_step"])

    def test_a_server_error_keeps_the_conversation(self):
        first = self.start()
        run, self.app._run_question = self.app._run_question, None
        self.assertEqual(self.reply(first, "year")[0], 500)
        self.app._run_question = run
        self.model.replies = [steps(measure(period="2025"))]
        self.assertEqual(self.reply(first, "year")[1]["outcome"], "answered")

    def test_only_the_documented_fields_are_accepted(self):
        first = self.start()
        for change in ({"question": "x"}, {"planner": "offline"}, {"model": "x"}, {"history": []}, {"sql": "x"}, {"turns": []},
                       {"asked": "x"}, {"understood": {}}, {"usage": {}},
                       {"turn": "1"}, {"turn": True}, {"turn": 1.0}, {"conversation": 5}, {"conversation": [{"from": "user"}]},
                       {"reply": ""}, {"reply": " "}, {"reply": 5}, {"reply": "x" * (MAX_REPLY_CHARS + 1)}, {"dataset": "other"}, {"mode": "x"}):
            with self.subTest(change):
                fields = {"dataset": "retail-demo", "mode": "agent", **change}
                status, error = self.reply(first, fields.pop("reply", "year"), **fields)
                self.assertEqual((status, list(error)), (400, ["error"]))
        talk = first["conversation"]
        body = {"conversation": talk["id"], "turn": 1, "reply": "year", "dataset": "retail-demo", "mode": "agent"}
        for missing in body:
            self.assertEqual(self.visitor.post({k: v for k, v in body.items() if k != missing}).status, 400)
        for headers in ({"Origin": "http://example.com"}, {"X_DataPilot_Token": "x"}, {"Host": "example.com"}):
            self.assertEqual(self.visitor.post(body, **headers).status, 403)
        self.assertEqual(len(self.model.asked), 1)
        self.model.replies = [steps(measure(period="2025"))]
        self.assertEqual(self.reply(first, "year")[1]["outcome"], "answered")  # none of these used it up

    def test_a_new_question_does_not_use_an_old_one(self):
        self.start("recent West sales")
        data = self.start("sales in 2025", steps(measure(period="2025")))
        self.assertEqual((data["outcome"], data["conversation"]["follows"]), ("answered", True))
        self.assertEqual(self.trace(data)["conversation"], [])
        self.assertNotIn("West", json.dumps(self.model.asked[-1][1]["conversation"]))

    def test_the_rules_page_has_no_conversation(self):
        visitor = Visitor(web.App(PORT, planner=RULES))
        data = visitor.ask("recent sales")[1]
        self.assertEqual((data["outcome"], data["conversation"]), ("clarify", None))
        self.assertTrue(re.search(r'<form id="talk" hidden>', visitor.page))


if __name__ == "__main__":
    unittest.main()
