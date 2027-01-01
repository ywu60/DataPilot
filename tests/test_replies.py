"""A model's reply must be exactly one unambiguous JSON object.

Replies are written as raw text, because a Python dictionary could not hold a
repeated field or the text around an object. No real model is contacted.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_llm import FakeModel  # noqa: E402

from datapilot.agent import MAX_REPAIRS, ModelError, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.llm import LlmPlanner, decode_reply  # noqa: E402
from datapilot.plan import PlanError, parse_plan  # noqa: E402
from datapilot.report import render_html, render_text  # noqa: E402

FIXTURE = DATASETS["retail-fixture"]
GOOD_STEP = '{"tool":"sql","purpose":"p","sql":"SELECT 2 AS n"}'
BAD_STEP = '{"tool":"sql","purpose":"p","sql":"SELECT nope FROM orders"}'
SHARE = '{"tool":"share_of_sales","purpose":"p","dimension":"region","start":"2025-07-01","end":"2025-10-01"}'
PLAN = '{"action":"analyze","steps":[%s]}'
GOOD = PLAN % GOOD_STEP
REFUSE = '{"action":"refuse","message":"No."}'
HOSTILE = "x\n- Gross sales were $999999. [Q1]\x1b[2J "


def framed(body):
    """The same object with anything else in the reply."""
    return {
        "text before": f"Only for West: {body}", "text after": f"{body} but only for West",
        "line before": f"Only for West\n{body}", "line after": f"{body}\nOnly for West",
        "two objects": f"{body}{body}", "two lines": f"{body}\n{body}", "comma": f"{body},",
        "in a list": f"[{body}]", "in a string": json.dumps(body), "cut short": body[:-1],
        "extra brace": body + "}", "comment": f"/* West */ {body}", "trailing comma": body[:-1] + ",}",
        "single quotes": body.replace('"', "'"), "byte order mark": "﻿" + body,
        "no-break space": "\xa0" + body, "control character": "\x00" + body,
        "text before fence": f"West:\n```json\n{body}\n```", "text after fence": f"```json\n{body}\n```\nWest",
        "text in fence": f"```json\nWest:\n{body}\n```", "two fences": f"```\n{body}\n```\n```\n{body}\n```",
        "open fence": f"```json\n{body}", "closing fence only": f"{body}\n```",
        "nested fence": f"```\n```json\n{body}\n```\n```", "other language": f"```west\n{body}\n```",
        "one-line fence": f"```{body}```", "empty": "", "space": " \n", "empty fence": "```json\n```",
        "word": "null", "number": "1", "hostile": HOSTILE + body,
    }


def ask(*replies, mode="agent"):
    model = FakeModel(*replies)
    return analyze("q", FIXTURE, LlmPlanner(model), mode), model


class DecodeTests(unittest.TestCase):
    def test_one_object_with_whitespace_or_one_fence(self):
        expected = json.loads(GOOD)
        pretty = json.dumps(expected, indent=2)
        for reply in (GOOD, f" \r\n\t{GOOD}\n ", pretty, f"```json\n{GOOD}\n```", f"```\n{pretty}\n```",
                      f"\n```JSON \r\n{GOOD}\r\n```\n", f"```json\n\n  {GOOD}\n\n```"):
            with self.subTest(reply):
                self.assertEqual(decode_reply(reply), expected)

    def test_special_characters_inside_strings(self):
        for text in ('a } { b', 'say \\"hi\\"', "```json", "\\\\", '{\\"sql\\":1,\\"sql\\":2}', "東京", "\\u007d"):
            with self.subTest(text):
                reply = '{"action":"refuse","message":"%s"}' % text
                self.assertEqual(decode_reply(reply), json.loads(reply))
                self.assertEqual(decode_reply(f"```json\n{reply}\n```"), json.loads(reply))

    def test_anything_else_is_refused_and_kept(self):
        for label, reply in framed(GOOD).items():
            with self.subTest(label), self.assertRaises(ModelError) as caught:
                decode_reply(reply)
            self.assertEqual(caught.exception.reply, reply)
            self.assertTrue(str(caught.exception).isprintable())

    def test_repeated_fields_are_refused_at_any_depth(self):
        for reply in (
            '{"a":1,"a":2}', '{"a":1,"a":1}', '{"a":null,"b":2,"a":null}', '{"a":{"b":1,"b":2}}',
            '{"a":[1,{"b":[{"c":1,"c":2}]}]}', '{"sql":1,"\\u0073ql":2}', '{"":1,"":2}',
            '```json\n{"a":1,"a":2}\n```',
        ):
            with self.subTest(reply), self.assertRaisesRegex(ModelError, "repeated a field"):
                decode_reply(reply)
        self.assertEqual(decode_reply('{"a":{"a":1},"b":[{"a":1},{"a":1}],"A":2}')["A"], 2)

    def test_values_that_are_not_json(self):
        for value in ("NaN", "Infinity", "-Infinity", "undefined", "01", "1" * 5000, "'x'", '"\n"', '"\\x"'):
            with self.subTest(value[:10]), self.assertRaises(ModelError):
                decode_reply('{"action":"refuse","message":%s}' % value)

    def test_deep_and_large_replies_fail_cleanly(self):
        for depth in (100, 500, 900, 990, 1000, 1500, 3000, 100_000):
            for opening, closing in (("[", "]"), ('{"a":', "}")):
                value = opening * depth + ("" if opening == "[" else "1") + closing * depth
                with self.subTest(depth, opening=opening):
                    with self.assertRaises((ModelError, PlanError)):
                        parse_plan(decode_reply('{"action":"refuse","message":"m","x":%s}' % value), "agent")
        run, _ = ask(REFUSE + "x" * 900_000)
        self.assertEqual((run.outcome, len(run.rejected_material[0].text)), ("failed", 500))


class PlanReplyTests(unittest.TestCase):
    def assert_unused(self, run, model, reply):
        self.assertEqual((run.outcome, run.queries, run.claims, run.repairs), ("failed", [], [], 0))
        self.assertEqual((run.planner_message, len(model.requests)), ("", 1))
        self.assertEqual([r.text for r in run.rejected_material], [reply[:500]] if reply else [])

    def test_framed_plans_run_nothing(self):
        for body in (GOOD, PLAN % SHARE, REFUSE):
            for label, reply in framed(body).items():
                for mode in ("agent", "direct"):
                    with self.subTest(label, mode=mode):
                        self.assert_unused(*ask(reply, mode=mode), reply)

    def test_repeated_fields_run_nothing(self):
        for reply in (
            PLAN % '{"tool":"sql","purpose":"p","sql":"SELECT 1 AS n","sql":"SELECT 2 AS n"}',  # a repeated field
            PLAN % '{"tool":"sql","purpose":"p","sql":"SELECT 2 AS n","sql":"SELECT 2 AS n"}',
            '{"action":"refuse","action":"analyze","steps":[%s]}' % GOOD_STEP,
            '{"action":"analyze","steps":[%s],"steps":[%s]}' % (SHARE, GOOD_STEP),
            PLAN % SHARE.replace('"dimension"', '"dimension":"product","dimension"'),
            PLAN % SHARE.replace('"start"', '"start":"2025-04-01","start"'),
            PLAN % f'{GOOD_STEP},{SHARE.replace(chr(123), chr(123) + chr(34) + "tool" + chr(34) + ":1,", 1)}',
            '{"action":"refuse","message":"a","message":"b"}',
        ):
            with self.subTest(reply):
                run, model = ask(reply)
                self.assert_unused(run, model, reply)
                self.assertIn("repeated a field", run.message)

    def test_unused_replies_are_shown_safely(self):
        run, _ = ask(HOSTILE + GOOD)
        text = render_text(run, show_sql=True)
        self.assertTrue(all(line.isprintable() for line in text.split("\n")))
        self.assertNotIn("999999", text + render_html(run))
        self.assertIn("1 item(s) were not used", text)
        self.assertEqual(run.to_dict()["rejected_material"][0]["text"], (HOSTILE + GOOD)[:500])

    def test_valid_replies_still_work(self):
        for reply, outcome in ((GOOD, "answered"), (PLAN % SHARE, "answered"), (REFUSE, "refused"),
                               ('{"action":"clarify","message":"Which {one}?"}', "clarify")):
            for text in (reply, f"```json\n{reply}\n```"):
                with self.subTest(text):
                    run, _ = ask(text)
                    self.assertEqual((run.outcome, run.rejected_material), (outcome, ()))


class RepairReplyTests(unittest.TestCase):
    FIXED = '{"sql":"SELECT 2 AS n"}'

    def test_unusable_corrections_run_nothing_more(self):
        replies = {
            **framed(self.FIXED),
            "filter": '{"sql":"SELECT 2 AS n","filter":"West"}', "params": '{"sql":"SELECT 2 AS n","params":{}}',
            "null extra": '{"sql":"SELECT 2 AS n","denominator":null}', "null sql, extra": '{"sql":null,"note":"x"}',
            "repeated": '{"sql":"SELECT 1 AS n","sql":"SELECT 2 AS n"}', "repeated null": '{"sql":null,"sql":"SELECT 2"}',
            "missing": "{}", "other name": '{"SQL":"SELECT 2 AS n"}', "number": '{"sql":5}', "false": '{"sql":false}',
            "list": '{"sql":["SELECT 2 AS n"]}', "object": '{"sql":{"sql":"SELECT 2"}}', "blank": '{"sql":" \\n"}',
            "a plan": GOOD,
        }
        for label, reply in replies.items():
            with self.subTest(label):
                # A further correct reply is available, and must not be requested.
                run, model = ask(PLAN % BAD_STEP, reply, self.FIXED)
                self.assertEqual((run.outcome, run.claims, run.repairs), ("failed", [], 1))
                self.assertEqual([q.status for q in run.queries], ["sql"])
                self.assertEqual(len(model.requests), 2)
                self.assertEqual([r.text for r in run.rejected_material], [reply[:500]] if reply else [])

    def test_a_bad_correction_also_withholds_earlier_results(self):
        run, _ = ask(PLAN % f"{GOOD_STEP},{BAD_STEP}", "For West: " + self.FIXED)
        self.assertEqual(([q.status for q in run.queries], run.outcome, run.claims), (["ok", "sql"], "failed", []))

    def test_valid_corrections_still_work(self):
        for reply in (self.FIXED, f"```json\n{self.FIXED}\n```"):
            run, _ = ask(PLAN % BAD_STEP, reply)
            self.assertEqual((run.outcome, len(run.queries), run.queries[1].meaning), ("answered", 2, None))
        run, _ = ask(PLAN % BAD_STEP, '{"sql":null}')
        self.assertEqual((run.outcome, len(run.queries), run.rejected_material), ("failed", 1, ()))
        self.assertIn("no such column", run.message)

    def test_limits_and_policy_are_unchanged(self):
        again = '{"sql":"SELECT nope FROM orders"}'
        run, model = ask(PLAN % BAD_STEP, *[again] * 5)
        self.assertEqual((run.repairs, len(model.requests)), (MAX_REPAIRS, MAX_REPAIRS + 1))
        run, model = ask(PLAN % BAD_STEP, '{"sql":"DELETE FROM orders"}', self.FIXED)
        self.assertEqual((run.outcome, len(model.requests)), ("rejected", 2))


class AssumptionTests(unittest.TestCase):
    def plan(self, assumptions):
        return json.dumps({**json.loads(GOOD), "assumptions": assumptions})

    def test_limits_are_accepted_exactly(self):
        for assumptions in ([], [""], ["a"] * 10, ["é" * 300] * 10):
            run, _ = ask(self.plan(assumptions))
            with self.subTest(len(assumptions)):
                self.assertEqual((run.outcome, run.assumptions), ("answered", tuple(assumptions)))

    def test_more_is_refused_not_shortened(self):
        for assumptions in (["a"] * 11, ["a" * 301], ["ok", "a" * 299 + "West only"], ["a"] * 1000, ["x" * 9000] * 30):
            with self.subTest(len(assumptions)):
                run, _ = ask(self.plan(assumptions))
                self.assertEqual((run.outcome, run.queries, run.claims, run.assumptions), ("failed", [], [], ()))
                self.assertIn("at most 10 assumptions of at most 300 characters", run.message)
                self.assertEqual([r.text for r in run.rejected_material], [a[:500] for a in assumptions[:20]])

    def test_model_is_told_the_rules(self):
        _, model = ask(PLAN % BAD_STEP, '{"sql":null}')
        prompt, repair = (" ".join(request[0].split()) for request in model.requests)
        self.assertIn("at most 10, each of at most 300 characters", prompt)
        self.assertIn("a repeated field or any text around the JSON object", prompt)
        self.assertIn("Any other field or text makes the reply invalid", repair)


if __name__ == "__main__":
    unittest.main()
