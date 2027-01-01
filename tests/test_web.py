"""The local web interface: request rules, sessions, downloads and limits.

``AppTests`` and ``ContentTests`` use no network. ``ServerTests`` open a real port on this
computer. ``scripts/check_web.mjs`` covers the page itself in a browser.
"""

from __future__ import annotations

import http.client
import io
import json
import os
import re
import socket
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from html import unescape
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stand_in import RULES  # noqa: E402
from datapilot import web  # noqa: E402
from datapilot.__main__ import main  # noqa: E402
from datapilot.agent import MAX_QUESTION_CHARS, Run, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.offline import OfflinePlanner  # noqa: E402
from datapilot.plan import QueryRecord  # noqa: E402
from datapilot.report import render_fragment, render_html  # noqa: E402

PORT = 8765
HOST = f"127.0.0.1:{PORT}"
BREAKDOWN = "Show gross sales by region for Q3 2025."
COMPARISON = "How did gross sales change from Q3 2025 to Q4 2025?"
SHARE = "What share of gross sales came from each region in Q3 2025?"
UNSUPPORTED = "Gross sales by region excluding online orders in Q3 2025"


def headers_of(values):
    message = Message()
    for name, value in values:
        message[name] = value
    return message


class Visitor:
    """A browser session that talks to an ``App`` directly."""

    def __init__(self, app, host=HOST):
        self.app, self.host = app, host
        page = self.get("/")
        self.page = page.body.decode()
        self.cookie = dict(page.headers)["Set-Cookie"].split(";")[0]
        self.token = re.search(r'name="datapilot-token" content="([^"]+)"', self.page)[1]

    def get(self, path, method="GET", **changes):
        return self.app.respond(method, path, self.headers({}, changes), lambda size: b"")

    def headers(self, usual, changes):
        values = {"Host": self.host, "Cookie": getattr(self, "cookie", None), **usual}
        values.update({name.replace("_", "-"): value for name, value in changes.items()})
        return headers_of((n, v) for n, v in values.items() if v is not None)

    def post(self, body, **changes):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        usual = {
            "Origin": f"http://{self.host}", "Content-Type": "application/json",
            "X-DataPilot-Token": self.token, "Content-Length": str(len(raw)),
        }
        return self.app.respond(
            "POST", "/analyze", self.headers(usual, changes), io.BytesIO(raw).read
        )

    def ask(self, question, dataset="retail-demo", **options):
        response = self.post({"question": question, "dataset": dataset, **options})
        return response.status, json.loads(response.body)


class Counter:
    """Runs questions and counts them."""

    def __init__(self, action=analyze):
        self.calls, self.action = 0, action

    def __call__(self, *args):
        self.calls += 1
        return self.action(*args)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.runs = Counter()
        self.app = web.App(PORT, self.runs, lambda: self.now, planner=RULES)
        self.visitor = Visitor(self.app)

    def assert_refused(self, response, *statuses):
        self.assertIn(response.status, statuses)
        self.assertEqual(list(json.loads(response.body)), ["error"])
        self.assertEqual(self.runs.calls, 0)

    def test_only_fixed_addresses_exist(self):
        for path in (
            "/index.html", "/static/app.js", "/app.js/", "/app.js?x=1", "//app.js", "/../README.md",
            "/..%2f..%2fREADME.md", "/static/../web.py", "/api_key.txt", "/.git/config", "/results/",
            "/results/../../README.md", "/results/" + "a" * 22, "/results/" + "a" * 22 + "/../report.html",
            "/results/" + "a" * 22 + "/run.py", "http://127.0.0.1/app.js", "", "*",
        ):
            with self.subTest(path):
                self.assert_refused(self.visitor.get(path), 404)

    def test_other_methods_are_refused(self):
        for method in ("HEAD", "PUT", "DELETE", "OPTIONS", "POST"):
            self.assert_refused(self.visitor.get("/", method), 405)
        self.assert_refused(self.visitor.get("/analyze"), 405)

    def test_the_host_must_be_exact(self):
        for host in (None, "", "127.0.0.1", "127.0.0.1:9", "example.com", f"example.com:{PORT}",
                     f"127.0.0.1.example.com:{PORT}", f"0.0.0.0:{PORT}", f"LOCALHOST:{PORT} "):
            with self.subTest(host):
                self.assert_refused(self.visitor.get("/", Host=host), 403)
                self.assert_refused(
                    self.visitor.post({"question": BREAKDOWN, "dataset": "retail-demo"}, Host=host), 403)
        twice = headers_of([("Host", HOST), ("Host", HOST)])
        self.assert_refused(self.app.respond("GET", "/", twice, None), 403)
        self.assertEqual(Visitor(self.app, f"localhost:{PORT}").ask(BREAKDOWN)[0], 200)

    def test_requests_from_other_sites_are_refused(self):
        body = {"question": BREAKDOWN, "dataset": "retail-demo"}
        for origin in (None, "null", "", "https://example.com", "http://127.0.0.1", f"https://{HOST}",
                       f"http://localhost:{PORT}", f"http://{HOST}/"):
            with self.subTest(origin):
                self.assert_refused(self.visitor.post(body, Origin=origin), 403)
        for site in ("cross-site", "same-site", "other"):
            self.assert_refused(self.visitor.post(body, Sec_Fetch_Site=site), 403)
            self.assert_refused(self.visitor.get("/", Sec_Fetch_Site=site, Sec_Fetch_Mode="no-cors"), 403)
            self.assert_refused(self.visitor.get("/app.js", Sec_Fetch_Site=site), 403)
        link = self.visitor.get("/", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate")
        self.assertEqual(link.status, 200)
        for response in (link, self.visitor.post(body)):
            self.assertFalse([n for n, _ in response.headers if n.lower().startswith("access-control")])

    def test_the_session_and_its_token_are_required(self):
        body = {"question": BREAKDOWN, "dataset": "retail-demo"}
        other = Visitor(self.app)
        self.assertNotEqual(other.cookie, self.visitor.cookie)
        for changes in (
            {"Cookie": None}, {"Cookie": "datapilot_8765=guess"}, {"X_DataPilot_Token": None},
            {"X_DataPilot_Token": "guess"}, {"X_DataPilot_Token": "\u00e9"},
            {"X_DataPilot_Token": other.token}, {"Cookie": other.cookie},
        ):
            with self.subTest(changes):
                self.assert_refused(self.visitor.post(body, **changes), 403)
        cookie = dict(self.visitor.get("/", Cookie=None).headers)["Set-Cookie"]
        self.assertTrue(cookie.endswith("; HttpOnly; SameSite=Strict; Path=/"))

    def test_only_the_documented_fields_are_accepted(self):
        good = {"question": BREAKDOWN, "dataset": "retail-demo"}
        for body in (
            b"", b"{", b"[]", b"null", b'"text"', b"\xff\xfe", b"[" * 15_000, b"{}",
            {"question": BREAKDOWN}, {"dataset": "retail-demo"},
            *({**good, extra: "x"} for extra in
              ("sql", "path", "planner", "api_key", "approval", "limits", "Question", "")),
            b'{"question": "a", "question": "b", "dataset": "retail-demo"}',
            *({**good, "question": value} for value in
              (None, 5, True, ["x"], {"a": 1}, "", "   ", "x" * (MAX_QUESTION_CHARS + 1))),
            *({**good, "dataset": value} for value in (None, 1, ["retail-demo"], "", "retail", "../x")),
            *({**good, "mode": value} for value in (None, 1, "", "AGENT", "sql")),
        ):
            with self.subTest(str(body)[:60]):
                self.assert_refused(self.visitor.post(body), 400)

    def test_body_rules(self):
        body = {"question": BREAKDOWN, "dataset": "retail-demo"}
        for length in (None, "", "-1", "+5", "1e3", "0x10", "\u0665", "9" * 30):
            self.assert_refused(self.visitor.post(body, Content_Length=length), 411)
        self.assert_refused(self.visitor.post(body, Transfer_Encoding="chunked"), 411)
        self.assert_refused(self.visitor.post(body, Content_Length="5000"), 400)  # cut short
        self.assert_refused(self.visitor.post(body, Content_Length=str(web.MAX_BODY_BYTES + 1)), 413)
        for kind in (None, "text/plain", "application/x-www-form-urlencoded"):
            self.assert_refused(self.visitor.post(body, Content_Type=kind), 415)

        def unread(size):
            raise AssertionError("a large body must not be read")

        headers = self.visitor.headers({"Content-Length": "999999"}, {})
        self.assert_refused(self.app.respond("POST", "/analyze", headers, unread), 413)

    def test_the_longest_question_fits(self):
        status, reply = self.visitor.ask("\U0001f600" * MAX_QUESTION_CHARS)
        self.assertEqual((status, reply["outcome"]), (200, "clarify"))

    def test_downloads_are_the_run_that_was_shown(self):
        kept = []

        def remember(*args):
            kept.append(analyze(*args))
            return kept[-1]

        self.runs.action = remember
        _, reply = self.visitor.ask(BREAKDOWN)
        report = self.visitor.get(reply["downloads"]["report.html"])
        trace = self.visitor.get(reply["downloads"]["trace.json"])
        (run,) = kept  # nothing ran again
        self.assertEqual(report.body.decode(), render_html(run))
        self.assertEqual(json.loads(trace.body), run.to_dict())
        self.assertIn(run.run_id, reply["html"])
        for response, kind in ((report, "html"), (trace, "json")):
            headers = dict(response.headers)
            self.assertEqual(headers["Content-Disposition"],
                             f'attachment; filename="datapilot-{run.run_id}.{kind}"')
            self.assertIn("sandbox", headers["Content-Security-Policy"])

    def test_another_session_cannot_download(self):
        _, reply = self.visitor.ask(BREAKDOWN)
        stranger = Visitor(self.app)
        for path in reply["downloads"].values():
            unknown = stranger.get("/results/" + "A" * 22 + "/report.html")
            for response in (stranger.get(path), self.visitor.get(path, Cookie=None)):
                self.assertEqual((response.status, response.body), (404, unknown.body))
            self.assertEqual(self.visitor.get(path, Sec_Fetch_Site="cross-site").status, 403)
            self.assertEqual(self.visitor.get(path).status, 200)

    def test_results_and_sessions_expire(self):
        path = self.visitor.ask(BREAKDOWN)[1]["downloads"]["report.html"]
        self.now += web.RESULT_SECONDS + 1
        self.assertEqual(self.visitor.get(path).status, 404)
        self.assertEqual(self.visitor.ask(BREAKDOWN)[0], 200)  # the session was used, so it lives on
        self.now += web.SESSION_SECONDS + 1
        status, reply = self.visitor.ask(BREAKDOWN)
        self.assertEqual(status, 403)
        self.assertIn("Reload", reply["error"])

    def test_stored_results_are_limited(self):
        with mock.patch.object(web, "MAX_RESULTS", 2):
            paths = [self.visitor.ask(BREAKDOWN)[1]["downloads"]["report.html"] for _ in range(3)]
            self.assertEqual([self.visitor.get(p).status for p in paths], [404, 200, 200])
        size = len(self.visitor.get(paths[2]).body)
        with mock.patch.object(web, "MAX_RESULT_BYTES", 3 * size):
            paths = [self.visitor.ask(BREAKDOWN)[1]["downloads"]["report.html"] for _ in range(4)]
            self.assertLessEqual(sum(r.size for r in self.app._results.values()), 3 * size)
            self.assertEqual(self.visitor.get(paths[-1]).status, 200)
        with mock.patch.object(web, "MAX_RESULT_BYTES", 100):
            status, reply = self.visitor.ask(BREAKDOWN)
            self.assertEqual((status, reply["downloads"]), (200, {}))  # shown, but not kept

    def test_sessions_are_limited_and_take_their_results_along(self):
        path = self.visitor.ask(BREAKDOWN)[1]["downloads"]["report.html"]
        for _ in range(web.MAX_SESSIONS):
            Visitor(self.app)
        self.assertEqual(len(self.app._sessions), web.MAX_SESSIONS)
        self.assertEqual((self.visitor.get(path).status, len(self.app._results)), (404, 0))

    def test_reloading_keeps_the_session(self):
        again = Visitor.__new__(Visitor)
        again.cookie = self.visitor.cookie
        Visitor.__init__(again, self.app)
        self.assertEqual((again.cookie, again.token), (self.visitor.cookie, self.visitor.token))

    def test_one_analysis_at_a_time(self):
        started, finish = threading.Event(), threading.Event()

        def slow(*args):
            started.set()
            finish.wait(10)
            return analyze(*args)

        self.runs.action = slow
        replies = []
        first = threading.Thread(target=lambda: replies.append(self.visitor.ask(BREAKDOWN)))
        first.start()
        started.wait(10)
        status, reply = Visitor(self.app).ask(BREAKDOWN)
        finish.set()
        first.join()
        self.assertEqual((status, self.runs.calls, replies[0][0]), (503, 1, 200))
        self.assertIn("Try again", reply["error"])
        self.assertEqual(self.visitor.ask(BREAKDOWN)[0], 200)

    def test_a_crash_is_reported_without_details(self):
        self.runs.action = mock.Mock(side_effect=RuntimeError("secret /Users/path"))
        with redirect_stderr(io.StringIO()) as log:
            status, reply = self.visitor.ask(BREAKDOWN)
        self.assertEqual(status, 500)
        self.assertEqual(log.getvalue(), "datapilot web: analysis failed: RuntimeError\n")
        self.assertNotIn("secret", json.dumps(reply))
        self.runs.action = analyze
        self.assertEqual(self.visitor.ask(BREAKDOWN)[0], 200)  # not stuck as busy


class ContentTests(unittest.TestCase):
    def setUp(self):
        self.visitor = Visitor(web.App(PORT, planner=RULES))

    def same_as_backend(self, question, dataset="retail-demo", mode="agent"):
        """The web reply shows what the backend returns for the same question."""
        run = analyze(question, DATASETS[dataset], OfflinePlanner(), mode)
        status, reply = self.visitor.ask(question, dataset, mode=mode)
        trace = json.loads(self.visitor.get(reply["downloads"]["trace.json"]).body)
        expected = run.to_dict()
        for item in (trace, expected):
            del item["run_id"], item["elapsed_ms"]
            for query in item["queries"]:
                del query["elapsed_ms"]
        self.assertEqual((status, reply["outcome"], trace), (200, run.outcome, expected))
        text = unescape(reply["html"])
        for claim in run.claims:
            self.assertIn(claim.text, text)
            for source in claim.evidence:
                self.assertIn(f'<a href="#{source.query_id}">', text)
        for query in run.queries:
            self.assertEqual(reply["html"].count(f'id="{query.query_id}"'), 1)
            self.assertIn(query.sql, text)
        return run, reply

    def test_the_three_workflows(self):
        for question, figures in (
            (BREAKDOWN, ("$78,663.90", "$19,378.80")),
            (COMPARISON, ("$64,233.75", "a decrease of $14,430.15 (18.3%)", "They do not show why.")),
            (SHARE, ("out of $78,663.90", "24.63%")),
        ):
            for mode in ("agent", "direct"):
                with self.subTest(question, mode=mode):
                    _, reply = self.same_as_backend(question, mode=mode)
                    if mode == "agent":
                        for figure in figures:
                            self.assertIn(figure, unescape(reply["html"]))
                    if question != COMPARISON:
                        self.assertIn("<svg", reply["html"])

    def test_hand_checked_fixture_amounts(self):
        # Q3 orders in docs/DATA_DICTIONARY.md: South 170, North 160 and West 120 dollars.
        _, reply = self.same_as_backend(BREAKDOWN, "retail-fixture")
        rows = re.findall(r"<tr><td>(\w+)</td><td[^>]*>([^<]+)</td></tr>", reply["html"])
        self.assertEqual(rows, [("South", "$170.00"), ("North", "$160.00"), ("West", "$120.00"),
                                ("Central", "$0.00"), ("East", "$0.00")])
        self.assertIn("$450.00", reply["html"])

    def test_questions_without_an_answer(self):
        for question, outcome, words in (
            (UNSUPPORTED, "clarify", "excluding"),
            ("Delete all orders from 2024.", "refused", "only reads data"),
            ("What were gross sales in Q1 2027?", "refused", "There is no data for 2027-Q1"),
            ("What was our revenue?", "clarify", "Which measure"),
        ):
            with self.subTest(question):
                run, reply = self.same_as_backend(question)
                self.assertEqual((run.outcome, run.queries, run.claims), (outcome, [], []))
                self.assertIn(words, unescape(reply["html"]))
                self.assertTrue(reply["next_step"])
                self.assertNotRegex(reply["html"], "<svg|<table|<details")

    def test_no_matching_sales(self):
        _, reply = self.same_as_backend("Gross sales for the East region in Q3 2025", "retail-fixture")
        self.assertIn("no matching sales", reply["next_step"])
        self.assertNotIn("$", reply["html"])  # no invented amount
        self.assertNotIn('class="evidence"', reply["html"].split('id="Q1"')[0])  # the result is in view

    def test_limitations_are_shown_and_evidence_is_folded(self):
        _, reply = self.same_as_backend(BREAKDOWN, "retail-fixture")
        visible, folded = reply["html"].split('<details class="evidence">')
        self.assertIn("equal sales", visible)
        self.assertIn('id="Q1"', folded)
        self.assertIn("Assumptions made by the planner (not verified)", folded)
        self.assertIn('id="Q2"', visible)

    def test_raw_results_stay_labelled_and_visible(self):
        raw = QueryRecord("Q1", "SELECT 1", {}, "ok", ("total",), ((999999,),), note="Trust me")
        page = render_fragment(Run("id", "q", "d", "1", "p", "agent", "answered", queries=[raw]))
        self.assertNotIn("<details class=\"evidence\">", page)
        self.assertIn("no verified units", page)
        self.assertIn("(not verified): Trust me", page)

    def test_untrusted_text_is_inert_and_visible(self):
        hostile = '"><img src=x onerror=alert(1)><script>alert(1)</script>\u202eevil\x1b[31m\u200b\ud800'
        _, reply = self.visitor.ask(hostile)
        report = self.visitor.get(reply["downloads"]["report.html"]).body.decode("utf-8")
        for text in (reply["html"], report):
            self.assertNotRegex(text, "<img|<script|[\u202e\x1b\u200b]")
            for shown in (r"\u202eevil", r"\x1b[31m", r"\u200b", r"\ud800"):
                self.assertIn(shown, text)
        trace = json.loads(self.visitor.get(reply["downloads"]["trace.json"]).body)
        self.assertEqual(trace["question"], hostile)  # the trace keeps the original

        record = QueryRecord("Q1", f"SELECT '{hostile}'", {hostile: hostile}, "ok", (hostile, "n"),
                             ((hostile, 1), ("b", 2)), note=hostile)
        page = render_fragment(Run("id", hostile, "d", "1", hostile, "agent", "refused", hostile,
                                   hostile, (hostile,), [record], limitations=(hostile,)))
        self.assertNotRegex(page, "<img|<script|[\u202e\x1b\u200b]")

    def test_ordinary_international_text_is_unchanged(self):
        for text in ("Ventas en Málaga – ¿cuánto?", "北部の売上", "مبيعات الشمال", "Umsatz für Köln 👍", r"C:\new"):
            self.assertIn(text, unescape(self.visitor.ask(text)[1]["html"]))

    def test_no_model_or_key_can_be_reached(self):
        settings = {"DATAPILOT_BASE_URL": "https://example.invalid", "DATAPILOT_MODEL": "m",
                    "DATAPILOT_API_KEY": "dummy"}
        banned = mock.Mock(side_effect=AssertionError("a provider was contacted"))
        with mock.patch.dict(os.environ, settings), \
                mock.patch("datapilot.llm.HttpChatModel.from_env", banned), \
                mock.patch("datapilot.llm.HttpChatModel.send", banned), \
                mock.patch("urllib.request.OpenerDirector.open", banned):
            for question in (BREAKDOWN, UNSUPPORTED):
                self.assertIn("planner offline-rules", self.visitor.ask(question)[1]["html"])
        banned.assert_not_called()
        self.assertNotRegex((ROOT / "src/datapilot/web.py").read_text(), r"\bllm\b|environ|api_key")

    def test_the_page_loads_nothing_from_elsewhere(self):
        files = [self.visitor.page] + [self.visitor.get(p).body.decode() for p in ("/app.js", "/app.css")]
        for text in files:
            self.assertNotRegex(text, r"https?://|@import|url\(|\{\{")
        policy = dict(self.visitor.get("/").headers)["Content-Security-Policy"]
        self.assertIn("default-src 'none'; script-src 'self'; style-src 'self'", policy)
        self.assertNotIn("unsafe", policy)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = web.Server(0, planner=RULES)
        self.port = self.server.server_port
        thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=()):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body, dict(headers))
        response = connection.getresponse()
        return response, response.read()

    def raw(self, data):
        with socket.create_connection(("127.0.0.1", self.port), 10) as connection:
            connection.sendall(data)
            received = b""
            while chunk := connection.recv(65536):
                received += chunk
        return received

    def test_a_question_over_the_network(self):
        page, text = self.request("GET", "/")
        token = re.search(r'name="datapilot-token" content="([^"]+)"', text.decode())[1]
        cookie = page.getheader("Set-Cookie").split(";")[0]
        body = json.dumps({"question": BREAKDOWN, "dataset": "retail-demo"})
        response, reply = self.request("POST", "/analyze", body, {
            "Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json",
            "X-DataPilot-Token": token, "Cookie": cookie})
        self.assertEqual(response.status, 200)
        self.assertIn("$78,663.90", json.loads(reply)["html"])
        for item in (page, response):
            self.assertEqual(item.getheader("Cache-Control"), "no-store")
            self.assertEqual(item.getheader("X-Content-Type-Options"), "nosniff")
        path = json.loads(reply)["downloads"]["trace.json"]
        self.assertEqual(self.request("GET", path, headers={"Cookie": cookie})[0].status, 200)
        self.assertEqual(self.request("GET", path)[0].status, 404)

    def test_it_listens_on_this_computer_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_broken_requests_do_not_echo_or_crash(self):
        with redirect_stderr(io.StringIO()) as log:
            for data in (b"nonsense<script>\r\n\r\n", b"BREW / HTTP/1.1\r\n\r\n", b"GET / HTTP/9.9\r\n\r\n",
                         b"GET /" + b"a" * 70_000 + b" HTTP/1.1\r\n\r\n",
                         b"GET /%00<script> HTTP/1.1\r\nHost: x\r\n\r\n"):
                with self.subTest(data[:30]):
                    received = self.raw(data)
                    self.assertNotIn(b"<script>", received)
                    self.assertNotIn(b"Traceback", received)
            self.assertEqual(self.request("GET", "/")[0].status, 200)
        self.assertEqual(log.getvalue(), "")

    def test_slow_requests_are_dropped(self):
        with mock.patch.object(web, "READ_SECONDS", 0.5):
            for start in (b"GET / HTT", b"POST /analyze HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                          b"Content-Length: 500\r\n\r\n{" % self.port):
                with socket.create_connection(("127.0.0.1", self.port), 10) as connection:
                    began = time.monotonic()
                    connection.sendall(start)
                    try:
                        while time.monotonic() - began < 5:  # one byte at a time, never finished
                            time.sleep(0.1)
                            connection.sendall(b"x")
                    except OSError:
                        pass
                    self.assertLess(time.monotonic() - began, 3)

    def test_connections_are_limited(self):
        idle = [socket.create_connection(("127.0.0.1", self.port), 10) for _ in range(web.MAX_CONNECTIONS)]
        time.sleep(0.3)
        with self.assertRaises((OSError, http.client.HTTPException)):
            self.request("GET", "/")
        for connection in idle:
            connection.close()
        time.sleep(0.3)
        self.assertEqual(self.request("GET", "/")[0].status, 200)


class CommandTests(unittest.TestCase):
    def test_invalid_ports_never_start_the_server(self):
        for port in ("", "1", "80", "1023", "65536", "99999", "100000", "-1", "-8765", "+8765",
                     "x", "8765x", "8765 ", " 8765", "8765\n", "8_765", "8765.0", "0x2250",
                     "00", "01024", "08765", "065535", "010240000", "065535999", "0" * 5000 + "8765",
                     "1" * 5000, "\u0661\u0662\u0663\u0664", "\uff18\uff17\uff16\uff15", "\x1b[31m8765"):
            with self.subTest(port[:12]), redirect_stderr(io.StringIO()) as err, \
                    mock.patch("datapilot.__main__.serve") as serve:
                with self.assertRaises(SystemExit) as stop:
                    main(["web", "--port", port])
                self.assertEqual(stop.exception.code, 2)
                serve.assert_not_called()
                message = err.getvalue().splitlines()[-1]
                self.assertIn("argument --port: must be 0 or a number from 1024 to 65535", message)
                self.assertLess(len(err.getvalue()), 400)
                self.assertNotIn("\x1b", err.getvalue())

    def test_valid_ports_are_used_as_given(self):
        for arguments, expected in (((), 8765), (("--port", "0"), 0), (("--port", "1024"), 1024),
                                    (("--port", "9999"), 9999), (("--port=10000",), 10000),
                                    (("--port", "65535"), 65535)):
            with self.subTest(arguments), mock.patch("datapilot.__main__.serve", return_value=0) as serve:
                self.assertEqual(main(["web", *arguments]), 0)
                self.assertEqual((serve.call_args.args[0], serve.call_args.args[1].label), (expected, "Local LLM: qwen3:4b"))

    def test_there_is_no_option_for_another_host_or_a_paid_model(self):
        for options in (["--host", "0.0.0.0"], ["--planner", "llm"], ["--planner", "offline"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["web", *options])

    def test_start_and_stop(self):
        with mock.patch.object(web.Server, "serve_forever", side_effect=KeyboardInterrupt), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["web", "--port", "0"]), 0)
        self.assertRegex(out.getvalue(), r"http://127\.0\.0\.1:\d+/ \(Local LLM: qwen3:4b\)")

    def test_a_busy_port_is_explained(self):
        with web.Server(0, planner=RULES) as server, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["web", "--port", str(server.server_port)]), 2)
        self.assertEqual(err.getvalue().count("\n"), 1)


if __name__ == "__main__":
    unittest.main()
