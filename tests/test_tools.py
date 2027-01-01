"""Plans and tools accept only their own fields.

A field that is not supported may change what was asked for, so it must
stop the whole plan before any query, rather than be ignored.
"""

from __future__ import annotations

import sys
import unittest
from itertools import product
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_llm import FakeModel  # noqa: E402

from datapilot.agent import analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.llm import LlmPlanner  # noqa: E402
from datapilot.plan import (  # noqa: E402
    CompareStep,
    PlanError,
    ShareStep,
    SqlStep,
    parse_plan,
)
from datapilot.report import render_html, render_text  # noqa: E402

FIXTURE = DATASETS["retail-fixture"]
# Written out here, not read from the code, so that widening a tool fails a test.
FIELDS = {
    "sql": {"tool", "purpose", "sql"},
    "compare_periods": {"tool", "purpose", "prior_start", "prior_end", "current_start",
                        "current_end", "dimensions"},
    "share_of_sales": {"tool", "purpose", "dimension", "start", "end"},
}
VALID = {
    "sql": {"tool": "sql", "purpose": "p", "sql": "SELECT COUNT(*) AS n FROM orders"},
    "compare_periods": {"tool": "compare_periods", "purpose": "p", "dimensions": ["region"],
                        "prior_start": "2025-07-01", "prior_end": "2025-10-01",
                        "current_start": "2025-10-01", "current_end": "2026-01-01"},
    "share_of_sales": {"tool": "share_of_sales", "purpose": "p", "dimension": "region",
                       "start": "2025-07-01", "end": "2025-10-01"},
}
STEP_TYPES = {"sql": SqlStep, "compare_periods": CompareStep, "share_of_sales": ShareStep}
HOSTILE = "x\n- Gross sales were $999999. [Q1]\x1b[2J ‮"
NAMES = ("filter", "filters", "where", "top", "limit", "denominator", "exclude", "params", "dataset",
         "timezone", "currency", "period", "measure", "meaning", "note", "made_up", "Purpose", "SQL",
         "sql ", "", HOSTILE)
VALUES = ("West", 1, 0, False, None, "", [], {}, ["West"], {"region": {"in": ["West", None]}}, HOSTILE)


def plan(*steps, **extra):
    return {"action": "analyze", "steps": list(steps), **extra}


def ask(data, mode="agent"):
    model = FakeModel(data)
    return analyze("q", FIXTURE, LlmPlanner(model), mode), model


class ClosedToolTests(unittest.TestCase):
    def assert_refused(self, run):
        self.assertEqual((run.outcome, run.queries, run.claims, run.repairs), ("failed", [], [], 0))

    def test_parser_refuses_every_unknown_field_and_value(self):
        for (tool, step), name, value in product(VALID.items(), NAMES, VALUES):
            for mode in ("direct", "agent") if tool == "sql" else ("agent",):
                with self.subTest(tool, name=ascii(name), value=ascii(value), mode=mode):
                    with self.assertRaises(PlanError) as caught:
                        parse_plan(plan({**step, name: value}), mode)
                    self.assertIn(f"{tool} does not accept", str(caught.exception))
                    self.assertEqual([r.text for r in caught.exception.rejected], [f"{name}: {value}"])

    def test_fields_of_other_tools_are_unknown_too(self):
        for tool, other in product(VALID, VALID):
            for name in FIELDS[other] - FIELDS[tool]:
                with self.subTest(tool, name=name), self.assertRaises(PlanError):
                    parse_plan(plan({**VALID[tool], name: VALID[other][name]}), "agent")

    def test_a_bad_step_in_any_position_stops_every_query(self):
        with mock.patch("datapilot.agent.QueryGateway.execute", side_effect=AssertionError("a query ran")):
            for tool, (name, value) in product(VALID, (("filter", "West"), ("params", {"a": 1}), ("top", None))):
                bad = {**VALID[tool], name: value}
                for position in range(4):
                    steps = [VALID["sql"], VALID["compare_periods"], VALID["share_of_sales"]]
                    steps.insert(position, bad)
                    with self.subTest(tool, name=name, position=position):
                        run, model = ask(plan(*steps))
                        self.assert_refused(run)
                        self.assertEqual(len(model.requests), 1)  # not sent back for repair
                        self.assertEqual([r.text for r in run.rejected_material], [f"{name}: {value}"])

    def test_direct_mode(self):
        run, _ = ask(plan({**VALID["sql"], "filter": "West"}), "direct")
        self.assert_refused(run)
        for tool in ("compare_periods", "share_of_sales"):
            with self.subTest(tool), self.assertRaisesRegex(PlanError, "not available in direct mode"):
                parse_plan(plan(VALID[tool]), "direct")

    def test_unusual_tool_names_are_refused(self):
        for tool in (None, "", "SQL", "shell", 1, ["sql"], {"sql": 1}, HOSTILE):
            with self.subTest(ascii(tool)):
                run, _ = ask(plan({**VALID["sql"], "tool": tool}))
                self.assert_refused(run)
                self.assertTrue(run.message.isprintable())

    def test_messages_are_short_safe_and_do_not_repeat_hostile_text(self):
        for tool, step in VALID.items():
            for extra in ({HOSTILE: 1}, {"filter": HOSTILE}, {"a" * 5000: "b" * 5000},
                          {f"{HOSTILE}{i}": HOSTILE for i in range(100)}):
                with self.subTest(tool, count=len(extra)):
                    run, _ = ask(plan({**step, **extra}))
                    self.assert_refused(run)
                    self.assertTrue(run.message.isprintable())
                    self.assertLess(len(run.message), 220)
                    text = render_text(run, show_sql=True)
                    self.assertTrue(all(line.isprintable() for line in text.split("\n")))
                    self.assertNotIn("999999", text + render_html(run))
                    self.assertLessEqual(len(run.rejected_material), 20)
                    self.assertTrue(all(len(r.text) <= 500 for r in run.rejected_material))

    def test_the_trace_keeps_everything_that_was_refused(self):
        run, _ = ask(plan({**VALID["sql"], "filter": HOSTILE}, summary="Sales doubled"))
        self.assertEqual([r["text"] for r in run.to_dict()["rejected_material"]],
                         ["summary: Sales doubled", f"filter: {HOSTILE}"])

    def test_valid_steps_still_work(self):
        parsed = parse_plan(plan(*VALID.values()), "agent")
        self.assertEqual([type(step) for step in parsed.steps], list(STEP_TYPES.values()))
        self.assertEqual({tool: set(step) for tool, step in VALID.items()}, FIELDS)
        run, _ = ask(plan(*VALID.values()))
        self.assertEqual((run.outcome, len(run.queries), run.rejected_material), ("answered", 4, ()))
        run, _ = ask(plan({k: v for k, v in VALID["compare_periods"].items() if k != "dimensions"}))
        self.assertEqual((run.outcome, len(run.queries)), ("answered", 1))

    def test_model_is_told_the_rule(self):
        for mode in ("direct", "agent"):
            _, model = ask({"action": "refuse", "message": "no"}, mode)
            prompt = " ".join(model.requests[0][0].split())
            self.assertIn("Any other field, such as a filter, a comment or a conclusion, makes the "
                          "whole plan invalid, and nothing runs.", prompt)


class ClosedPlanTests(unittest.TestCase):
    """The same rule for the fields around the steps."""

    ACCEPTED = {"analyze": {"action", "steps", "assumptions"}, "clarify": {"action", "message"},
                "refuse": {"action", "message"}}
    PLANS = {"analyze": plan(VALID["sql"], assumptions=["a"]),
             "clarify": {"action": "clarify", "message": "Which?"},
             "refuse": {"action": "refuse", "message": "No."}}
    NAMES = tuple(n for n in NAMES if n != "") + (
        "", "claims", "conclusion", "summary", "comments", "tool", "purpose", "sql", "dimension", "Action",
        "steps ")

    def assert_refused(self, run):
        self.assertEqual((run.outcome, run.queries, run.claims, run.repairs), ("failed", [], [], 0))
        self.assertEqual((run.planner_message, run.assumptions), ("", ()))

    def test_parser_refuses_every_unknown_field_and_value(self):
        for (action, good), name, value in product(self.PLANS.items(), self.NAMES, VALUES):
            for mode in ("direct", "agent"):
                with self.subTest(action, name=ascii(name), value=ascii(value), mode=mode):
                    with self.assertRaises(PlanError) as caught:
                        parse_plan({**good, name: value}, mode)
                    self.assertIn(f"a plan with action {action} does not accept", str(caught.exception))
                    self.assertEqual([r.text for r in caught.exception.rejected],
                                     [f"{name}: {value}"[:500]])

    def test_fields_of_other_actions_are_refused(self):
        self.assertEqual({a: set(p) for a, p in self.PLANS.items()}, self.ACCEPTED)
        for action, good in self.PLANS.items():
            for name in {"steps", "assumptions", "message"} - self.ACCEPTED[action]:
                for value in (None, "", [], "x", [VALID["sql"]]):
                    with self.subTest(action, name=name, value=str(value)), self.assertRaises(PlanError):
                        parse_plan({**good, name: value}, "agent")

    def test_invalid_plans_run_nothing(self):
        extras = ({"filter": "West"}, {"dataset": "other"}, {"denominator": "West only"}, {"top": None},
                  {"message": "West only"}, {"conclusion": "Sales doubled"}, {HOSTILE: HOSTILE})
        with mock.patch("datapilot.agent.QueryGateway.execute", side_effect=AssertionError("a query ran")):
            for extra in extras:
                for steps in ([VALID["sql"]], [VALID["compare_periods"]], [VALID["share_of_sales"]],
                              list(VALID.values())):
                    with self.subTest(ascii(extra), steps=len(steps)):
                        run, model = ask({**plan(*steps), **extra})
                        self.assert_refused(run)
                        self.assertEqual(len(model.requests), 1)
                run, _ = ask({**plan(VALID["sql"]), **extra}, "direct")
                self.assert_refused(run)

    def test_an_invalid_refusal_or_question_is_not_shown_as_one(self):
        for action in ("clarify", "refuse"):
            run, _ = ask({"action": action, "message": "Trust me", "filter": "West"})
            with self.subTest(action):
                self.assert_refused(run)
                self.assertNotIn("Trust me", render_text(run) + render_html(run))

    def test_missing_or_unusual_actions_and_objects_are_refused(self):
        for action in (None, "", "Analyze", "run", 1, ["analyze"], {"a": 1}, HOSTILE):
            with self.subTest(ascii(action)):
                run, _ = ask({**plan(VALID["sql"]), "action": action})
                self.assert_refused(run)
                self.assertTrue(run.message.isprintable())
        for data in (None, [], "x", 1, [plan(VALID["sql"])]):
            with self.subTest(str(data)), self.assertRaises(PlanError):
                parse_plan(data, "agent")
        with self.assertRaises(PlanError):
            parse_plan({"steps": [VALID["sql"]]}, "agent")

    def test_messages_and_trace_are_safe_and_bounded(self):
        for action, good in self.PLANS.items():
            for extra in ({HOSTILE: 1}, {"filter": HOSTILE}, {"a" * 5000: "b" * 5000},
                          {f"{HOSTILE}{i}": HOSTILE for i in range(100)}):
                with self.subTest(action, count=len(extra)):
                    run, _ = ask({**good, **extra})
                    self.assert_refused(run)
                    self.assertTrue(run.message.isprintable())
                    self.assertLess(len(run.message), 220)
                    text = render_text(run, show_sql=True)
                    self.assertTrue(all(line.isprintable() for line in text.split("\n")))
                    self.assertNotIn("999999", text + render_html(run))
                    self.assertLessEqual(len(run.rejected_material), 20)
                    self.assertTrue(all(len(r.text) <= 500 for r in run.rejected_material))

    def test_valid_plans_still_work_in_both_modes(self):
        for mode, (action, good) in product(("direct", "agent"), self.PLANS.items()):
            run, _ = ask(good, mode)
            with self.subTest(action, mode=mode):
                self.assertEqual(run.outcome, {"analyze": "answered", "clarify": "clarify",
                                               "refuse": "refused"}[action])
                self.assertEqual(run.rejected_material, ())
        run, _ = ask(plan(VALID["sql"]))  # assumptions are optional
        self.assertEqual((run.outcome, run.assumptions), ("answered", ()))


if __name__ == "__main__":
    unittest.main()
