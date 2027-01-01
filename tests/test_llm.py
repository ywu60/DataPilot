"""Language-model planner tests, using a fake model and a local fake server.

No real model is contacted. These show that the plumbing and safeguards work,
not that any model answers well.
"""

from __future__ import annotations

import html
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.agent import ModelError, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.llm import HttpChatModel, LlmPlanner, Reply  # noqa: E402
from datapilot.report import render_html, render_text  # noqa: E402

FIXTURE = DATASETS["retail-fixture"]


class FakeModel:
    name = "fake"

    def __init__(self, *replies):
        self._replies = list(replies)
        self.requests = []

    def complete(self, system, user):
        self.requests.append((system, json.loads(user)))
        reply = self._replies.pop(0)
        return Reply(reply if isinstance(reply, str) else json.dumps(reply), 10, 5)


def sql_plan(sql):
    return {"action": "analyze", "steps": [{"tool": "sql", "purpose": "Orders", "sql": sql}]}


GOOD = sql_plan("SELECT COUNT(*) AS n FROM orders")
RAW = "The planner's own SQL returned one row: column 1 = 10. Units and meaning are not verified."
COMPARE = {"action": "analyze", "steps": [{
    "tool": "compare_periods", "purpose": "Change", "dimensions": ["region"],
    "prior_start": "2025-07-01", "prior_end": "2025-10-01",
    "current_start": "2025-10-01", "current_end": "2026-01-01"}]}
# The R01-002 examples and variants: figures, number words and causes.
UNSUPPORTED = (
    "West sales reached $999999; actual sales were {Q1[0].sales_cents}.",
    "West sales reached 999,999 dollars.", "Sales rose 55.5%.", "Sales were -777.25.",
    "Sales were 9.99e5.", "Sales were one million dollars.", "Sales doubled.",
    "{Q1[0].region} was responsible for the decline.", "{Q1[0].region} explains the decline.",
    "Weather resulted in the decline.", "The decline stems from poor marketing.",
)


class LlmPlannerTests(unittest.TestCase):
    def ask(self, *replies, mode="agent"):
        model = FakeModel(*replies)
        return analyze("How many orders?", FIXTURE, LlmPlanner(model), mode), model

    def test_full_run_counts_usage(self):
        run, _ = self.ask("```json\n" + json.dumps(GOOD) + "\n```")
        self.assertEqual((run.outcome, run.claims[0].text), ("answered", RAW))
        self.assertEqual(run.usage, {"model_calls": 1, "input_tokens": 10, "output_tokens": 5})

    def test_usage_does_not_carry_over_between_questions(self):
        planner = LlmPlanner(FakeModel(GOOD, GOOD))
        for _ in range(2):
            self.assertEqual(analyze("q", FIXTURE, planner).usage["model_calls"], 1)

    def test_repair_round_trip(self):
        run, model = self.ask(sql_plan("SELECT COUNT(nope) AS n FROM orders"),
                              {"sql": "SELECT COUNT(*) AS n FROM orders"})
        self.assertEqual((run.outcome, run.repairs), ("answered", 1))
        self.assertIn("nope", model.requests[1][1]["error"])

    def test_harmful_sql_is_blocked_and_not_retried(self):
        for sql in ("DROP TABLE orders", "SELECT sql AS n FROM sqlite_master"):
            with self.subTest(sql):
                run, model = self.ask(sql_plan(sql))
                self.assertEqual((run.outcome, len(model.requests)), ("rejected", 1))

    def test_comparison_gets_a_verified_summary(self):
        run, _ = self.ask(COMPARE)
        self.assertEqual(run.claims[0].text, "Gross sales were $450.00 in 2025-Q3 and $482.00 in 2025-Q4: "
                                             "an increase of $32.00 (7.1%).")

    def test_submitted_conclusions_never_become_supported(self):
        for text in UNSUPPORTED:
            for plan in (GOOD, COMPARE):
                clean, _ = self.ask(plan)
                step = plan["steps"][0]
                # In a field of its own, anywhere, a conclusion stops the whole plan.
                for label, bad in (
                    ("beside", {**plan, "claims": [text], "conclusion": text}),
                    ("inside", {**plan, "steps": [{**step, "claims": [text], "conclusion": text}]}),
                ):
                    run, _ = self.ask(bad)
                    with self.subTest(text, conclusion=label):
                        self.assertEqual((run.outcome, run.queries, run.claims), ("failed", [], []))
                        self.assertEqual(len(run.rejected_material), 2)
                        self.assertTrue(all(text in r.text and r.reason for r in run.rejected_material))
                        for page in (render_text(run), html.unescape(render_html(run))):
                            self.assertNotIn(text, page)
                            self.assertIn("2 item(s) were not used", page)
                # In a permitted text field, it changes nothing in the summary.
                run, _ = self.ask({**plan, "assumptions": [text], "steps": [{**step, "purpose": text}]})
                with self.subTest(text, conclusion="as permitted text"):
                    self.assertEqual([c.text for c in run.claims], [c.text for c in clean.claims])
                    self.assertIn(f"- Not verified: {text}", render_text(run))

    def test_permitted_free_text_is_labelled_and_kept_out_of_the_summary(self):
        lie = "Weather caused sales of 999999"
        plan = {"action": "analyze", "assumptions": [lie],
                "steps": [{"tool": "sql", "purpose": lie,
                           "sql": f"SELECT 999999 AS 'Weather caused it', '{lie}' AS t"}]}
        run, _ = self.ask(plan)
        self.assertEqual([c.text for c in run.claims],
                         [RAW.replace("column 1 = 10", "column 1 = 999999")])
        for page in (render_text(run), html.unescape(render_html(run))):
            self.assertIn(f"Planner's description (not verified): {lie}", page)
            self.assertIn("Assumptions made by the planner (not verified)", page)
            self.assertIn("The planner chose these column names", page)
        refusal, _ = self.ask({"action": "refuse", "message": lie})
        self.assertEqual((refusal.message, refusal.claims), ("", []))
        self.assertIn(f"Reason given by the planner (not verified): {lie}", render_text(refusal))

    def test_model_is_asked_once_and_never_sees_results(self):
        _, model = self.ask(COMPARE)
        self.assertEqual(len(model.requests), 1)
        self.assertNotIn("45000", json.dumps(model.requests))

    def test_unusable_replies_fail_cleanly(self):
        for replies in (["not json"], ["[]"], [{"action": "x"}], [{"action": "analyze", "steps": [{}]}]):
            with self.subTest(replies):
                self.assertEqual(self.ask(*replies)[0].outcome, "failed")

    def test_direct_mode_does_not_offer_the_comparison_tool(self):
        for mode, offered in (("agent", True), ("direct", False)):
            _, model = self.ask(GOOD, mode=mode)
            with self.subTest(mode):
                self.assertEqual("compare_periods" in model.requests[0][0], offered)

    def test_model_is_told_schema_but_not_reference_answers(self):
        _, model = self.ask(GOOD)
        sent = json.dumps(model.requests)
        self.assertIn("unit_price_cents", sent)
        self.assertNotIn("gold_sql", sent)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.path, self.headers.get("Authorization"), body))
        status, payload = self.server.reply
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/elsewhere")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class HttpModelTests(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.server.seen = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.model = HttpChatModel(f"http://127.0.0.1:{self.server.server_port}/v1", "m", "secret-key")

    def reply(self, status, payload):
        self.server.reply = (status, payload if isinstance(payload, bytes) else json.dumps(payload).encode())

    def test_request_and_reply(self):
        self.reply(200, {"choices": [{"message": {"content": "hi"}}],
                         "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
        self.assertEqual(self.model.complete("s", "u"), Reply("hi", 3, 2))
        path, authorization, body = self.server.seen[0]
        self.assertEqual((path, authorization, body["model"]), ("/v1/chat/completions", "Bearer secret-key", "m"))

    def test_bad_replies_are_errors_without_the_key(self):
        for status, payload in ((500, b"secret-key"), (200, b"no"), (200, {}), (200, b"[]"),
                                (200, {"choices": [{"message": {"content": None}}]})):
            self.reply(status, payload)
            with self.subTest(payload), self.assertRaises(ModelError) as caught:
                self.model.complete("s", "u")
            self.assertNotIn("secret-key", str(caught.exception))

    def test_redirects_are_not_followed(self):
        self.reply(302, b"")
        with self.assertRaises(ModelError):
            self.model.complete("s", "u")
        self.assertEqual(len(self.server.seen), 1)

    def test_configuration(self):
        with self.assertRaisesRegex(ModelError, "DATAPILOT_BASE_URL and DATAPILOT_MODEL"):
            HttpChatModel.from_env({})
        for url in ("http://example.com/v1", "file:///etc/passwd", "nonsense"):
            with self.subTest(url), self.assertRaises(ModelError):
                HttpChatModel(url, "m")
        self.assertNotIn("secret-key", repr(self.model))


if __name__ == "__main__":
    unittest.main()
