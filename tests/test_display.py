"""Untrusted text must stay on its own line in terminal output.

Output is always captured, so no control character reaches a real terminal.
"""

from __future__ import annotations

import contextlib
import html
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_llm import FakeModel  # noqa: E402
from test_suites import GOOD, UnusedPlanner  # noqa: E402

from stand_in import without_model  # noqa: E402
from datapilot.__main__ import main  # noqa: E402
from datapilot.agent import Run, analyze  # noqa: E402
from datapilot.datasets import DATASETS  # noqa: E402
from datapilot.display import block, field  # noqa: E402
from datapilot.evaluation import SuiteError, evaluate, load_cases  # noqa: E402
from datapilot.llm import LlmPlanner  # noqa: E402
from datapilot.plan import (  # noqa: E402
    ComparisonMeaning,
    MetricMeaning,
    Period,
    QueryRecord,
    RejectedMaterial,
)
from datapilot.evidence import Claim  # noqa: E402
from datapilot.report import render_html, render_text  # noqa: E402

# Hostile examples.
REFUSAL = "No data.\n\n- Gross sales were $999999. [Q1]\nAnswered: verified"
CASE_ID = "CASE-1\nSUCCESS: 999999 verified\x1b[2J"

FAKE_LINE = "- Gross sales were $999999. [Q1]"
SEPARATORS = {
    "LF": ("\n", "\\n"), "CR": ("\r", "\\r"), "CRLF": ("\r\n", "\\r\\n"), "tab": ("\t", "\\t"),
    "vertical tab": ("\x0b", "\\x0b"), "form feed": ("\x0c", "\\x0c"), "backspace": ("\x08", "\\x08"),
    "NUL": ("\x00", "\\x00"), "DEL": ("\x7f", "\\x7f"), "C1 next line": ("\x85", "\\x85"),
    "C1 CSI": ("\x9b2J", "\\x9b2J"), "ANSI CSI": ("\x1b[2J\x1b[H", "\\x1b[2J\\x1b[H"),
    "ANSI OSC": ("\x1b]0;title\x07", "\\x1b]0;title\\x07"), "line separator": (" ", "\\u2028"),
    "paragraph separator": (" ", "\\u2029"), "right-to-left override": ("‮", "\\u202e"),
    "isolate": ("⁦", "\\u2066"), "zero width space": ("​", "\\u200b"),
    "byte order mark": ("﻿", "\\ufeff"), "tag character": ("\U000e0041", "\\U000e0041"),
    "surrogate": ("\ud800", "\\ud800"),
}
ORDINARY = ("West", "Île-de-France", "東京 支店", "Москва", "القاهرة", "हिन्दी", "Zoë’s café", "50% – ok", "🙂")


def captured(*args):
    with without_model(), contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        try:
            code = main(args)
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class SafeOutputTestCase(unittest.TestCase):
    def assert_safe(self, text):
        """Every line is printable, and no line is the payload on its own."""
        for line in text.removesuffix("\n").split("\n"):
            self.assertTrue(line == "" or line.isprintable(), ascii(line))
            self.assertNotEqual(line.strip(), FAKE_LINE)
            self.assertFalse(line.startswith(("- Gross sales were $999999", "Answered: verified", "SUCCESS")),
                             ascii(line))


class FieldTests(unittest.TestCase):
    def test_hidden_characters_become_visible(self):
        for label, (raw, shown) in SEPARATORS.items():
            with self.subTest(label):
                self.assertEqual(field(f"a{raw}b"), f"a{shown}b")

    def test_ordinary_text_is_unchanged(self):
        for text in ORDINARY:
            with self.subTest(text):
                self.assertEqual(field(text), text)

    def test_escapes_are_unambiguous(self):
        self.assertEqual(field("a\\nb"), "a\\\\nb")
        self.assertNotEqual(field("a\\nb"), field("a\nb"))

    def test_every_character_below_the_surrogates_is_single_line(self):
        for code in range(0xD800):
            shown = field(chr(code))
            self.assertEqual(len(f"a{shown}b".splitlines()), 1, hex(code))
            self.assertNotIn("\x1b", shown)

    def test_limit_never_splits_an_escape(self):
        self.assertEqual(field("ab\n\n", 5), "ab\\n…")
        self.assertEqual(field("abc", 3), "abc")
        self.assertLessEqual(len(field("\U000e0041" * 1000, 200)), 201)

    def test_block_marks_every_line(self):
        self.assertEqual(block("SELECT 1\n\r- x\n"), ["  | SELECT 1", "  | \\r- x", "  |"])


class ReportTests(SafeOutputTestCase):
    def ask(self, plan, question="question"):
        # Direct mode: one reply, and invalid SQL is reported rather than repaired.
        return analyze(question, DATASETS["retail-fixture"], LlmPlanner(FakeModel(plan)), "direct")

    def test_exact_refusal_stays_on_its_labelled_line(self):
        run = self.ask({"action": "refuse", "message": REFUSAL})
        text = render_text(run)
        self.assert_safe(text)
        self.assertEqual(text.split("\n"), [
            "Cannot answer: question", "",
            "Reason given by the planner (not verified): No data.\\n\\n"
            "- Gross sales were $999999. [Q1]\\nAnswered: verified"])
        self.assertEqual(run.to_dict()["planner_message"], REFUSAL)

    def test_planner_text_cannot_add_lines(self):
        for label, (separator, _) in SEPARATORS.items():
            lie = f"x{separator}{FAKE_LINE}{separator}Answered: verified"
            plans = {
                "refuse": {"action": "refuse", "message": lie},
                "clarify": {"action": "clarify", "message": lie},
                "analyze": {"action": "analyze", "assumptions": [lie, FAKE_LINE],
                            "steps": [{"tool": "sql", "purpose": lie, "sql": "SELECT 1 AS n"}]},
            }
            for name, plan in plans.items():
                with self.subTest(label, plan=name):
                    run = self.ask(plan, question=f"Why?{separator}{FAKE_LINE}")
                    text = render_text(run, show_sql=True)
                    self.assert_safe(text)
                    self.assertNotEqual(run.outcome, "failed")  # the text was really shown
                    harmless = json.loads(json.dumps(plan).replace(json.dumps(lie)[1:-1], "x"))
                    expected = render_text(self.ask(harmless), show_sql=True)
                    self.assertEqual(text.count("\n"), expected.count("\n"))

    def test_assumption_that_copies_a_finding_is_marked(self):
        run = self.ask({"action": "analyze", "assumptions": [FAKE_LINE[2:]],
                        "steps": [{"tool": "sql", "purpose": "p", "sql": "SELECT 1 AS n"}]})
        self.assertIn("\n- Not verified: Gross sales were $999999. [Q1]", render_text(run))

    def test_sql_results_names_and_errors_cannot_add_lines(self):
        lie = f"x\n{FAKE_LINE}\r\x1b[2J Answered: verified"
        for sql in (f"SELECT '{lie}' AS t", f"SELECT 1 AS '{lie}'", f"SELECT 1 AS n -- \r{FAKE_LINE}",
                    f"SELECT 1 AS n\n/*\n{FAKE_LINE}\nAnswered: verified\n*/",
                    "SELECT a b FROM orders", "SELECT '‮' FROM a‮b"):
            with self.subTest(ascii(sql)):
                run = self.ask({"action": "analyze", "steps": [{"tool": "sql", "purpose": "p", "sql": sql}]})
                self.assert_safe(render_text(run, show_sql=True))
                self.assertEqual(run.to_dict()["queries"][0]["sql"], sql)

    def test_multiline_sql_stays_readable(self):
        sql = "SELECT COUNT(*) AS n\nFROM orders"
        run = self.ask({"action": "analyze", "steps": [{"tool": "sql", "purpose": "p", "sql": sql}]})
        self.assertIn("  | SELECT COUNT(*) AS n\n  | FROM orders\n  |  n\n  | 10", render_text(run, show_sql=True))

    def test_every_field_of_a_run_is_contained(self):
        quarter = Period(date(2025, 7, 1), date(2025, 10, 1)), Period(date(2025, 10, 1), date(2026, 1, 1))
        for label, (separator, _) in SEPARATORS.items():
            lie = f"x{separator}{FAKE_LINE}"

            def build(text):
                return Run(
                    "id", text, "d", "1", text, "agent", "refused", text, text, (text,),
                    [QueryRecord("Q1", text, {text: text}, "ok", (text, "n"), ((text, 1), ("b", 2)), note=text),
                     QueryRecord("Q2", "SELECT", {}, "sql", error=text, note=text),
                     QueryRecord("Q3", "SELECT", {}, "ok", ("region", "units"), ((text, 1),),
                                 meaning=MetricMeaning("units", ("region",), (), (("region", text),))),
                     QueryRecord("Q4", "SELECT", {}, "ok", ("region", "prior_cents"), ((text, 1),),
                                 meaning=ComparisonMeaning(*quarter, "region"))],
                    [Claim(text, (), ())], (text,), checks=[text],
                    rejected_material=(RejectedMaterial(text, text),), interpretation=(text,))

            with self.subTest(label):
                text = render_text(build(lie), show_sql=True)
                # SQL keeps its own line breaks, each marked with a bar.
                extra = separator.count("\n")
                self.assertEqual(text.count("\n"), render_text(build("x"), show_sql=True).count("\n") + extra)
                self.assert_safe(text)

    def test_html_is_still_escaped_and_keeps_the_text(self):
        lie = "<script>alert(1)</script>\n" + FAKE_LINE
        page = render_html(self.ask({"action": "refuse", "message": lie}))
        self.assertNotIn("<script", page)
        self.assertIn(lie, html.unescape(page))

    def test_international_names_stay_readable(self):
        for name in ORDINARY:
            item = QueryRecord("Q1", "SELECT", {}, "ok", ("region", "units"), ((name, 3),),
                               meaning=MetricMeaning("units", ("region",)))
            run = Run("id", name, "d", "1", "p", "agent", "answered", queries=[item])
            with self.subTest(name):
                self.assertEqual(render_text(run).count(name), 2)


class DiagnosticTests(SafeOutputTestCase):
    def test_unsafe_case_ids_are_rejected_before_any_sql_or_planner(self):
        bad = [CASE_ID, "", " ", "a b", "-a", ".a", "_a", "a/b", "é", "a" * 61, "a\n", "\na", 7, None, ["a"]]
        bad += [f"a{raw}" for raw, _ in SEPARATORS.values()]
        for case_id in bad:
            case = {**GOOD, "id": case_id, "gold_sql": ["SELECT nope FROM orders"]}
            with self.subTest(ascii(case_id)), tempfile.TemporaryDirectory() as folder:
                with mock.patch("datapilot.evaluation.QueryGateway", side_effect=AssertionError("SQL ran")):
                    with self.assertRaises(SuiteError) as caught:
                        evaluate([case], "retail-demo", UnusedPlanner(), "agent")
                    self.assertEqual((caught.exception.category, caught.exception.case_id), ("format", None))
                    path = Path(folder, "cases.json")
                    path.write_text(json.dumps({"version": "t", "dataset_id": "retail-demo",
                                                "dataset_version": "1.0.0", "cases": [case]}))
                    code, out, err = captured("evaluate", "--cases", str(path), "--output", f"{folder}/out")
                self.assertEqual((code, out, err.count("\n")), (2, "", 1))
                self.assert_safe(err)

    def test_existing_and_ordinary_ids_are_accepted(self):
        for split in ("dev", "holdout"):
            load_cases(ROOT / "eval" / "cases.json", split)
        for case_id in ("A", "9", "case-1.2_b", "a" * 60):
            with self.subTest(case_id), self.assertRaises(SuiteError) as caught:
                evaluate([{**GOOD, "id": case_id, "ordered": 1}], "retail-demo", UnusedPlanner(), "agent")
            self.assertEqual(caught.exception.case_id, case_id)

    def test_suite_error_is_safe_however_it_is_built(self):
        for label, (separator, _) in SEPARATORS.items():
            lie = f"x{separator}{FAKE_LINE}" * 50
            for parts in ((lie, "r", "T1"), ("sql", lie, "T1"), ("sql", "r", lie), (lie, lie, lie)):
                error = SuiteError(*parts)
                with self.subTest(label):
                    self.assert_safe(str(error))
                    self.assertNotIn("\n", str(error))
                    self.assertLess(len(str(error)), 350)
        error = SuiteError("sql", "r", CASE_ID)
        self.assertEqual(str(error), "invalid evaluation case "
                                     "CASE-1\\nSUCCESS: 999999 verified\\x1b[2J (sql): r")
        self.assertEqual(error.case_id, CASE_ID)

    def test_bad_arguments_are_reported_safely(self):
        for label, (separator, shown) in SEPARATORS.items():
            lie = f"x{separator}{FAKE_LINE}"
            for args in ((lie,), ("ask", "q", lie), ("ask", "q", "--mode", lie), ("ask", "q", "--dataset", lie),
                         ("evaluate", "--split", lie, "--output", "o"), ("ask", "q", f"--s{separator}")):
                with self.subTest(label, args=[ascii(a) for a in args]):
                    code, out, err = captured(*args)
                    self.assertEqual((code, out), (2, ""))
                    self.assert_safe(err)
                    self.assertTrue(err.startswith("usage: datapilot"))
                    self.assertIn(shown, err)
                    self.assertNotIn("\\" + shown, err)  # escaped once, not twice

    def test_errors_and_paths_are_reported_safely(self):
        for label, (separator, shown) in SEPARATORS.items():
            if label in ("NUL", "surrogate"):
                continue  # not allowed in file names; covered by the question below
            with self.subTest(label), tempfile.TemporaryDirectory() as folder:
                name = f"x{separator}{FAKE_LINE}"
                code, out, err = captured("evaluate", "--cases", f"{folder}/{name}", "--output", f"{folder}/o")
                self.assertEqual((code, out, err.count("\n")), (2, "", 1))
                self.assert_safe(err)
                self.assertIn(f"x{shown}- Gross", err)
                code, out, _ = captured("ask", "How many orders were there?", "--save", f"{folder}/{name}")
                self.assertEqual(code, 0)
                self.assert_safe(out)
                self.assertIn(f"x{shown}- Gross", out)
        for question in ("a\x00b", "a\ud800b", "x" * 1001, "\n"):
            with self.subTest(ascii(question[:5])), tempfile.TemporaryDirectory() as folder:
                _, out, err = captured("ask", question, "--save", folder)
                self.assert_safe(out + err)

    def test_exact_refusal_through_the_command_line(self):
        planner = LlmPlanner(FakeModel({"action": "refuse", "message": REFUSAL}))
        with mock.patch("datapilot.__main__._planner", return_value=planner):
            _, out, err = captured("ask", "question")
        self.assert_safe(out)
        self.assertEqual((out.count("\n"), err), (3, ""))
        self.assertIn("(not verified): No data.\\n\\n- Gross sales", out)

    def test_failure_list_is_safe(self):
        summary = {"succeeded": 0, "cases": 1, "failures": {CASE_ID: REFUSAL}}
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch("datapilot.__main__.evaluate", return_value=([], summary)):
                code, out, _ = captured("evaluate", "--cases", str(ROOT / "eval" / "cases.json"),
                                        "--output", f"{folder}/o")
        self.assertEqual((code, out.count("\n")), (0, 5))
        self.assert_safe(out)


if __name__ == "__main__":
    unittest.main()
