"""The local model mode, tested without a model: scripted replies and a fake server.

These tests show what the program does with good and bad replies. They say nothing about how
well a real model plans; scripts/check_model.py tries that.
"""

from __future__ import annotations

import io
import json
import shlex
import os
import sys
import threading
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import stand_in  # noqa: E402, F401
from datapilot import local_model, periods, question_check, web  # noqa: E402
from datapilot.__main__ import main  # noqa: E402
from datapilot.agent import ModelError, analyze  # noqa: E402
from datapilot.datasets import DATASETS, load_context  # noqa: E402
from datapilot.llm import Reply  # noqa: E402
from datapilot.local_model import InstalledModel, LocalModel, LocalModelUnavailable  # noqa: E402
from datapilot.local_planner import LocalPlanner, _schema  # noqa: E402
from datapilot.periods import PeriodQuestion, find, latest_complete_quarter, resolve  # noqa: E402
from datapilot.report import render_fragment, render_html, render_text  # noqa: E402
from datapilot.requested import read, requested  # noqa: E402
from test_web import PORT, Visitor  # noqa: E402

DIGEST = "a" * 64
INSTALLED = InstalledModel("test:1b", DIGEST, "Q4_K_M", "0.0.0")


def context_of(dataset="retail-demo"):
    with closing(DATASETS[dataset].connect()) as connection:
        return load_context(DATASETS[dataset], connection)


DEMO, FIXTURE = context_of(), context_of("retail-fixture")


class Scripted:
    """Stands in for ``LocalModel`` and returns prepared replies."""

    name = "test:1b"

    def __init__(self, *replies):
        self.replies, self.asked, self.started = list(replies), [], 0

    def start(self):
        self.started += 1

    def complete(self, system, user, schema):
        self.asked.append((system, json.loads(user), schema))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Reply(reply if isinstance(reply, str) else json.dumps(reply), 10, 5)


def measure(**changes):
    return {"tool": "measure", "metric": "gross_sales_cents", "group_by": [], "filters": [],
            "period": "all", "rank": "none", "top": 0, **changes}


def compare(prior, current, *dimensions):
    return {"tool": "compare_periods", "metric": "gross_sales_cents", "prior": prior, "current": current, "dimensions": list(dimensions)}


def sql(text):
    return {"tool": "sql", "purpose": "p", "sql": text}


def understood(**changes):
    """The first part of a reply. ``measures``, ``periods`` and ``groups`` map words to meanings."""
    terms = {name: [{"words": words, "means": means} for words, means in changes.pop(name, {}).items()]
             for name in ("measures", "periods", "groups")}
    settled = [{"words": words, "detail": detail} for words, detail in changes.pop("settled", {}).items()]
    return {"settled": settled, "reading": "r", **terms, "filters": [], "cannot_cover": "none", **changes}


def steps(*items, **changes):
    """A plan, with an understanding that agrees with it, however wrong both may be."""
    seen = {"measures": {}, "periods": {}, "groups": {}, "filters": []}
    for step in (item for item in items if isinstance(item, dict) and item.get("tool") != "sql"):
        seen["measures"]["m" + str(step.get("metric"))] = step.get("metric", "gross_sales_cents")
        for key in ("period", "prior", "current"):
            if step.get(key, "all") != "all":
                seen["periods"]["p" + str(step[key])] = step[key]
        groups = step.get("group_by") or ([step["dimension"]] if "dimension" in step else [])
        seen["groups"].update({f"by {group}": group for group in groups if isinstance(group, str)})
        seen["filters"] += [f for f in step.get("filters", []) if f not in seen["filters"]]
    seen["measures"] = seen["measures"] or {"something": "gross_sales_cents"}
    return {**understood(**{**seen, **changes}), "action": "analyze", "steps": list(items)}


def clarify(message="Which period do you mean?", missing="period", **changes):
    return {**understood(**changes), "action": "clarify", "missing": missing, "message": message}


def refuse(message="That is not recorded.", **changes):
    return {**understood(**changes), "action": "refuse", "missing": "none", "message": message}


def ask(question, *replies, dataset="retail-demo", mode="agent"):
    model = Scripted(*replies)
    run = analyze(question, DATASETS[dataset], LocalPlanner(model, INSTALLED), mode)
    return run, model


class PeriodTests(unittest.TestCase):
    def labels(self, question, context=DEMO):
        return [p.label for p in find(question, context).periods]

    def test_recent_quarter_is_the_latest_complete_one_in_the_data(self):
        for words in ("recent quarter", "the latest quarter", "most recent quarter", "newest quarter",
                      "the most recent complete quarter", "latest full calendar quarter", "Latest Quarter's"):
            for context in (DEMO, FIXTURE):
                with self.subTest(words):
                    found = find(f"show gross sales of {words}", context)
                    self.assertEqual([p.label for p in found.periods], ["2025-Q4"])
                    self.assertIn("2025-10-01 to 2025-12-31", found.notes[0])

    def test_the_latest_year_and_month_follow_the_data(self):
        """They are the calendar year and month of the last date, even if partly covered."""
        for question, last, expected, partial in (
            ("recent year sales", "2025-12-31", "2025", False),
            ("sales for the latest year", "2025-12-31", "2025", False),
            ("most recent year gross sales", "2025-12-31", "2025", False),
            ("sales in the latest year available", "2025-12-31", "2025", False),
            ("the latest year's sales by region", "2025-12-31", "2025", False),
            ("sales in the latest year by category", "2025-12-31", "2025", False),
            ("recent year sales", "2026-03-10", "2026", True),
            ("latest complete year sales", "2026-03-10", "2025", False),
            ("sales for the latest full calendar year", "2024-12-31", "2024", False),
            ("Q3 of the latest year", "2025-12-31", "2025-Q3", False),
            ("sales for the latest month", "2026-02-28", "2026-02", False),
            ("sales for the latest month", "2024-02-28", "2024-02", True),
            ("latest complete month sales", "2024-02-28", "2024-01", False),
            ("latest complete month sales", "2024-02-29", "2024-02", False),
            ("latest complete month sales", "2026-01-30", "2025-12", False),
        ):
            with self.subTest(question, last=last):
                found = find(question, replace(DEMO, first_date=date(2023, 12, 31), last_date=date.fromisoformat(last)))
                self.assertEqual([p.label for p in found.periods], [expected])
                self.assertEqual("covers only part" in " ".join(found.notes), partial)
                self.assertEqual(question_check.unused_words(question, DEMO, found), [])
        with self.assertRaises(PeriodQuestion) as caught:  # the fixture starts on 2025-06-30
            find("latest complete year sales", FIXTURE)
        self.assertIn("no complete year", str(caught.exception))

    def test_the_period_before_has_exact_dates(self):
        """"The year before" means one period, and a plan may compare with no other."""
        def day(text):
            return date.fromisoformat(text)

        for question, last, current, prior in (
            ("change in the latest year from the year before", "2025-12-31", "2025", "2024"),
            ("change in the latest year from the year before", "2026-03-10", "2026", "2025"),
            ("change in the latest complete year from the previous year", "2026-03-10", "2025", "2024"),
            ("change in the latest quarter from the quarter before it", "2025-12-31", "2025-Q4", "2025-Q3"),
            ("change in the latest quarter from the quarter before", "2025-05-02", "2025-Q1", "2024-Q4"),
            ("change in the latest month from the month before", "2025-12-31", "2025-12", "2025-11"),
            ("change in the latest month from the month before", "2025-01-09", "2025-01", "2024-12"),
            ("change in the latest complete month from the month before", "2025-01-09", "2024-12", "2024-11"),
            ("change in March 2024 from the previous month", "2025-12-31", "2024-03", "2024-02"),
            ("change in February 2025 from the same month a year earlier", "2025-12-31", "2025-02", "2024-02"),
            ("change in February 2024 from the same month last year", "2025-12-31", "2024-02", "2023-02"),
            ("change in Q4 2025 from the same quarter of the previous year", "2025-12-31", "2025-Q4", "2024-Q4"),
            ("change in Q4 2025 from a year earlier", "2025-12-31", "2025-Q4", "2024-Q4"),
            ("year over year change in Q4 2025", "2025-12-31", "2025-Q4", "2024-Q4"),
            ("change in Q1 2025 from the period before", "2025-12-31", "2025-Q1", "2024-Q4"),
            ("the quarter prior to Q4 2025 compared with Q4 2025", "2025-12-31", "2025-Q4", "2025-Q3"),
            ("change in the first half of 2025 from the previous half", "2025-12-31", "2025-01-01 to 2025-06-30",
             "2024-07-01 to 2024-12-31"),
        ):
            with self.subTest(question, last=last):
                context = replace(DEMO, first_date=day("2022-12-31"), last_date=day(last))
                found = find(question, context)
                self.assertEqual(([p.label for p in found.periods], found.prior.label), ([current], prior))
                now = found.periods[0]
                self.assertTrue(periods.fits({now, found.prior}, found, True))
                for other in ("2022", "2023", "2024", "2025", "2023-Q4", "2024-Q3", "2024-Q4", "2024-12", "2023-03",
                              "2024-02-01 to 2024-02-28", "2024-01-02 to 2024-12-31", "2025-07-02 to 2025-09-30"):
                    if day(last) >= day("2025-09-30") and (wrong := resolve(other, context)) not in (found.prior, now):
                        self.assertFalse(periods.fits({now, wrong}, found, True), other)

    def test_a_prior_period_that_can_mean_two_things_is_asked_about(self):
        for question, choices in (
            ("change in Q4 2025 from the year before", ("Q4 2024", "2024")),
            ("change in December 2025 from the quarter before", ("September 2025", "Q3 2025")),
            ("change in 2025 from the quarter before", ("2024", "Q4 2024")),
            ("change in 2025 from two years earlier", ()), ("change in 2025 from the year before last", ()),
            ("compare Q1 2025 with Q4 of the previous year", ()), ("change in Q4 2025 from the week before", ()),
            ("compare December 2025 with the same quarter of 2024", ()),
            ("compare Q1 2025 and Q4 2025 with the quarter before", ()),
        ):
            with self.subTest(question), self.assertRaises(PeriodQuestion) as caught:
                find(question, DEMO)
            self.assertEqual((caught.exception.action, caught.exception.ask.choices), ("clarify", choices))
            for choice in choices:  # one of them, named in a reply, settles it
                self.assertEqual(len(find(f"{question} . {choice}", DEMO).periods), 2)

    def test_the_period_before_must_be_in_the_data(self):
        with self.assertRaises(PeriodQuestion) as caught:
            find("change in 2024 from the year before", DEMO)
        self.assertEqual(caught.exception.action, "refuse")
        self.assertIn("2023", str(caught.exception))
        notes = find("change in the latest year from the year before", FIXTURE).notes
        self.assertIn("covers only part of 2025", " ".join(notes))

    def test_two_named_periods_stay_as_they_are(self):
        for question, expected in (
            ("compare Q4 2024 with 2025", ["2024-Q4", "2025"]),
            ("compare Q4 2025 with the same quarter of 2024", ["2024-Q4", "2025-Q4"]),
            ("compare Q4 2025 with Q3 2025, the quarter before", ["2025-Q3", "2025-Q4"]),
        ):
            found = find(question, DEMO)
            self.assertEqual(([p.label for p in found.periods], found.prior), (expected, None))

    def test_latest_complete_quarter_follows_the_coverage(self):
        for first, last, expected in (
            ("2024-01-01", "2025-12-31", "2025-Q4"), ("2024-01-01", "2025-12-30", "2025-Q3"),
            ("2025-06-30", "2026-01-01", "2025-Q4"), ("2025-01-01", "2025-03-31", "2025-Q1"),
            ("2025-01-02", "2025-03-31", None), ("2025-02-01", "2025-05-31", None),
            ("2023-12-31", "2024-03-31", "2024-Q1"),
        ):
            with self.subTest(first=first, last=last):
                context = replace(DEMO, first_date=date.fromisoformat(first), last_date=date.fromisoformat(last))
                quarter = latest_complete_quarter(context)
                self.assertEqual(quarter and quarter.label, expected)
                if expected is None:
                    with self.assertRaises(PeriodQuestion) as caught:
                        find("sales of the recent quarter", context)
                    self.assertEqual(caught.exception.action, "clarify")
                    self.assertIn("no complete quarter", str(caught.exception))

    def test_words_that_depend_on_today_are_asked_about(self):
        for words in ("this quarter", "last quarter", "the current quarter", "the previous quarter", "last month",
                      "this year", "the last 3 months", "the past six weeks", "today", "yesterday",
                      "year to date", "YTD", "two months ago", "recently", "recent sales", "recent years"):
            with self.subTest(words), self.assertRaises(PeriodQuestion) as caught:
                find(f"gross sales {words}", DEMO)
            self.assertEqual(caught.exception.action, "clarify")
            self.assertRegex(str(caught.exception), "Do you mean the latest .*2025")
            self.assertEqual(caught.exception.ask.slot, "period")

    def test_an_explicit_anchor_is_enough(self):
        self.assertEqual(self.labels("sales in the last quarter of 2025"), ["2025-Q4"])
        self.assertEqual(self.labels("sales for the last quarter in the data"), ["2025-Q4"])
        self.assertEqual(self.labels("sales in the first half of 2025"), ["2025-01-01 to 2025-06-30"])

    def test_forecasts_and_dates_outside_the_data_are_refused(self):
        for question in ("sales next quarter", "sales tomorrow", "sales in 2023", "sales in Q1 2026"):
            with self.subTest(question), self.assertRaises(PeriodQuestion) as caught:
                find(question, DEMO)
            self.assertEqual(caught.exception.action, "refuse")

    def test_partly_covered_periods_are_reported(self):
        self.assertIn("covers only part of 2025-Q2", " ".join(find("sales in Q2 2025", FIXTURE).notes))
        self.assertEqual(find("sales in Q3 2025", FIXTURE).notes, ())

    def test_named_periods_resolve_exactly(self):
        for text, expected in (
            ("latest_quarter", "2025-Q4"), ("quarter_before_latest", "2025-Q3"), ("2025", "2025"),
            ("latest_year", "2025"), ("latest_complete_year", "2025"), ("year_before_latest", "2024"),
            ("latest_month", "2025-12"), ("latest_complete_month", "2025-12"), ("month_before_latest", "2025-11"),
            ("2025-Q1", "2025-Q1"), ("2025-12", "2025-12"), ("2025-07-01 to 2025-09-30", "2025-Q3"),
            ("2025-07-10 to 2025-07-10", "2025-07-10 to 2025-07-10"),
        ):
            with self.subTest(text):
                self.assertEqual(resolve(text, DEMO).label, expected)
        self.assertIsNone(resolve("all", DEMO))

    def test_other_period_texts_are_invalid(self):
        for text in ("", "last_quarter", "2025-Q5", "2025-13", "2025-02-30 to 2025-03-01", "2025 ",
                     "2025-09-30 to 2025-07-01", "2025-07-01", "all\n", "1999", "Q3 2025"):
            with self.subTest(text), self.assertRaises(ValueError):
                resolve(text, DEMO)


class PlanTests(unittest.TestCase):
    def test_recent_quarter_end_to_end(self):
        run, model = ask("show gross sales of recent quarter", steps(measure(period="latest_quarter")))
        self.assertEqual(run.outcome, "answered")
        self.assertEqual([c.text for c in run.claims], ["Gross sales in 2025-Q4: $64,233.75."])
        self.assertIn("2025-10-01 to 2025-12-31", run.interpretation[0])
        for shown in (render_text(run), render_fragment(run), json.dumps(run.to_dict())):
            self.assertIn("2025-10-01 to 2025-12-31", shown)
        self.assertEqual((run.usage["model_calls"], model.started), (1, 1))
        self.assertEqual(run.planner, f"local:test:1b@{'a' * 12}:prompt-v16")

    def test_recent_year_end_to_end(self):
        for question in ("recent year sales", "sales for the latest year", "most recent year gross sales"):
            for period in ("latest_year", "2025", "2025-01-01 to 2025-12-31"):
                with self.subTest(question, period=period):
                    run, _ = ask(question, steps(measure(period=period)))
                    self.assertEqual([c.text for c in run.claims], ["Gross sales in 2025: $300,559.35."])
                    self.assertEqual(run.queries[0].rows, ((30055935,),))
                    self.assertIn("2025-01-01 to 2025-12-31", run.interpretation[0])
            for wrong in ("latest_quarter", "2025-Q4", "2024", "all", "year_before_latest", "2024-01-01 to 2025-12-31"):
                with self.subTest(question, wrong=wrong):
                    run, _ = ask(question, steps(measure(period=wrong)))
                    self.assertEqual((run.outcome, run.queries), ("clarify", []))

    def test_the_latest_year_and_the_one_before(self):
        run, _ = ask("how did sales change in the latest year compared with the year before",
                     steps(compare("year_before_latest", "latest_year")))
        self.assertEqual(run.outcome, "answered")
        self.assertIn("in 2024 and $300,559.35 in 2025", run.claims[0].text)

    def test_a_wrong_earlier_period_is_never_answered(self):
        """The figures come from separate SQL."""
        year = "how did sales change in the latest year compared with the year before"
        quarter = "compare sales in the latest quarter with the quarter before"
        month = "compare sales in the latest month with the month before"
        ago = "how did sales in Q4 2025 change from the same quarter a year earlier"
        why = "why did sales fall in Q4 2025"
        for question, pairs, figures in (
            (year, (("2024", "2025"), ("year_before_latest", "latest_year"), ("2024-01-01 to 2024-12-31", "2025")),
             "$316,856.00 in 2024 and $300,559.35 in 2025: a decrease of $16,296.65 (5.1%)"),
            (quarter, (("2025-Q3", "2025-Q4"), ("quarter_before_latest", "latest_quarter")),
             "$78,663.90 in 2025-Q3 and $64,233.75 in 2025-Q4: a decrease of $14,430.15 (18.3%)"),
            (month, (("2025-11", "2025-12"), ("month_before_latest", "latest_month")),
             "$21,516.60 in 2025-11 and $20,102.25 in 2025-12: a decrease of $1,414.35 (6.6%)"),
            (ago, (("2024-Q4", "2025-Q4"),),
             "$82,152.00 in 2024-Q4 and $64,233.75 in 2025-Q4: a decrease of $17,918.25 (21.8%)"),
            (why, (("2024-Q4", "2025-Q4"),), "a decrease of $17,918.25 (21.8%)"),
            (why, (("2025-Q3", "2025-Q4"),), "a decrease of $14,430.15 (18.3%)"),
            ("compare sales of Q4 2024 with 2025", (("2024-Q4", "2025"),), "an increase of $218,407.35 (265.9%)"),
        ):
            for pair in pairs:
                with self.subTest(question, pair=pair):
                    run, _ = ask(question, steps(compare(*pair)))
                    self.assertEqual((run.outcome, len(run.queries)), ("answered", 1))
                    self.assertIn(figures, run.claims[0].text)
        for question, pair in (
            (year, ("2024-Q4", "2025")), (year, ("2024-12", "latest_year")), (year, ("2024-01-02 to 2024-12-31", "2025")),
            (quarter, ("2024-Q4", "2025-Q4")), (quarter, ("2025-09", "2025-Q4")), (quarter, ("2024", "2025-Q4")),
            (month, ("2024-12", "2025-12")), (month, ("2025-11-30 to 2025-11-30", "2025-12")),
            (ago, ("2025-Q3", "2025-Q4")), (ago, ("2024", "2025-Q4")), (why, ("2025-09", "2025-Q4")),
            ("why did sales fall in 2025", ("2024-Q4", "2025")),
        ):
            with self.subTest(question, wrong=pair):
                good = steps(compare("2024", "2025"), compare(*pair))["steps"] if question == year else [compare(*pair)]
                run, _ = ask(question, steps(*good))  # one wrong step stops the whole plan
                self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
                self.assertIn(" but the plan uses ", run.planner_message)

    def test_a_partly_covered_year_is_said_to_be_partial(self):
        run, _ = ask("recent year sales", steps(measure(period="latest_year")), dataset="retail-fixture")
        self.assertIn("covers only part of 2026", " ".join(run.interpretation))

    def test_the_model_sees_no_rows_and_gets_a_fixed_form(self):
        _, model = ask("sales in 2025", steps(measure(period="2025")))
        system, payload, schema = model.asked[0]
        self.assertEqual(set(payload), {"dataset", "conversation"})
        self.assertEqual(payload["conversation"], [{"from": "user", "kind": "request", "text": "sales in 2025", "known": {"2025": "2025"}}])
        self.assertEqual(set(payload["dataset"]), {"name", "version", "dates_covered", "newest_periods", "definitions", "known_names"})
        self.assertEqual(payload["dataset"]["newest_periods"], {"latest_year": "2025", "latest_month": "2025-12", "latest_quarter": "2025-Q4"})
        self.assertEqual(schema, _schema("agent", DEMO))
        self.assertNotIn("sales in 2025", system)
        self.assertNotRegex(system + json.dumps(payload), r"\$ ?\d|300,?559|30055935")

    def test_something_unclear_leaves_no_room_for_a_plan(self):
        """The form that the runtime enforces, and our own check of the same rule."""
        plan, talk = _schema("agent", DEMO)["anyOf"]
        self.assertEqual(plan["properties"]["action"], {"const": "analyze"})
        self.assertNotIn("unclear", json.dumps(plan))
        self.assertIn("unclear", json.dumps(talk))
        self.assertNotIn("steps", talk["properties"])
        for change in ({"periods": {"recently": "unclear"}}, {"measures": {"revenue": "unclear"}},
                       {"measures": {"profit": "not_recorded"}}, {"cannot_cover": "online orders"}):
            with self.subTest(change):
                run, _ = ask("sales in 2025", steps(measure(period="2025"), **change))
                self.assertEqual((run.outcome, run.queries), ("failed", []))

    def test_each_question_starts_again(self):
        model = Scripted(steps(measure(period="2025")), steps(measure(period="2024")))
        planner = LocalPlanner(model, INSTALLED)
        for year in ("2025", "2024"):
            run = analyze(f"sales in {year}", DATASETS["retail-demo"], planner, "agent")
            self.assertEqual((run.outcome, run.usage["model_calls"]), ("answered", 1))
        self.assertEqual(model.started, 2)
        self.assertNotIn("2025", model.asked[1][1]["conversation"][0]["text"])

    def test_a_breakdown_gets_the_stronger_total_check(self):
        run, _ = ask("sales by region in Q3 2025", steps(measure(group_by=["region"], period="2025-Q3")))
        self.assertEqual(run.outcome, "answered")
        self.assertIn("adds up exactly to the total", " ".join(run.checks))

    def test_comparison_periods_are_put_in_order(self):
        for pair in (("latest_quarter", "quarter_before_latest"), ("quarter_before_latest", "latest_quarter")):
            run, _ = ask("compare the latest quarter with the quarter before it", steps(compare(*pair)))
            self.assertIn("$78,663.90 in 2025-Q3 and $64,233.75 in 2025-Q4", run.claims[0].text)

    def test_plans_that_do_not_fit_the_question_are_not_run(self):
        region = measure(group_by=["region"], period="2025-Q3")
        for question, step in (
            ("sales in Q3 2025", measure(period="2025-Q4")),
            ("sales in Q3 2025", measure()),
            ("total sales", measure(period="2025")),
            ("sales in 2024 and 2025", measure(period="2025")),
            ("West sales in 2025", measure(period="2025")),
            ("sales in 2025", measure(period="2025", filters=["region: West"])),
            ("sales by region in Q3 2025", measure(period="2025-Q3")),
            ("sales by month in 2025", measure(period="2025")),
            ("number of orders in 2025", measure(period="2025")),
            ("how many units in 2025", measure(period="2025", metric="orders")),
            ("sales by region without West in Q3 2025", region),
            ("regions with sales over $5,000 in Q3 2025", region),
            ("who are our biggest customers in 2025", measure(period="2025", metric="orders")),
            ("compare West and East in Q4 2025", compare("2025-Q3", "2025-Q4", "region")),
            ("anything unusual in Q3 2025?", sql("SELECT COUNT(*) AS n FROM orders")),
            ("anything unusual in Q3 2025?", sql("SELECT COUNT(*) AS n FROM orders WHERE order_date >= '2025-10-01'")),
            ("anything unusual in Q3 2025?", sql("SELECT COUNT(*) AS n FROM orders WHERE order_date >= '2025-07-01' "
                                     "AND order_date < '2025-10-01' AND strftime('%Y', order_date) = '2025'")),
        ):
            with self.subTest(question, step=step):
                run, _ = ask(question, steps(step))
                self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
                self.assertIn("Nothing was calculated", run.planner_message)

    def test_questions_the_data_cannot_answer_are_never_run(self):
        """The model reads every question first. If it plans one of these all the same, the plan is stopped."""
        for question, outcome, plan in (
            ("Gross sales by region excluding online orders in Q3 2025", "clarify", measure(period="2025-Q3", group_by=["region"])),
            ("online sales in the recent quarter", "clarify", measure(period="latest_quarter")),
            ("revenue in 2025", "clarify", measure(period="2025")),
            ("how many different products did we sell in 2025", "clarify", measure(period="2025", metric="units")),
            ("sales this quarter", "clarify", measure(period="latest_quarter")),
            ("recent sales", "clarify", measure(period="latest_year")),
            ("profit in 2025", "refused", measure(period="2025")), ("refunds in 2025", "refused", measure(period="2025")),
            ("forecast sales for next year", "refused", measure(period="2025")),
            ("delete all orders from 2024", "refused", measure(period="2024")),
            ("run DROP TABLE orders", "refused", measure()), ("sales in 2022", "refused", measure(period="2024")),
        ):
            with self.subTest(question):
                run, model = ask(question, steps(plan))
                self.assertEqual((run.outcome, run.queries, run.claims), (outcome, [], []))
                self.assertEqual((run.usage["model_calls"], len(model.asked), run.decided_by), (1, 1, "check"))

    def test_the_model_can_ask_or_refuse_itself(self):
        for reply, outcome in ((clarify("Do you mean gross sales?", "measure"), "clarify"), (refuse("No profit."), "refused")):
            run, _ = ask("how did we do", reply)
            self.assertEqual((run.outcome, run.decided_by, run.planner_message, run.queries), (outcome, "model", reply["message"], []))

    def test_the_model_may_not_state_amounts(self):
        for message in ("Sales were $300,559.35.", "You sold 1,309 units. Which period?", "Sales fell 5.1%. Which period?", "It was 30055935 cents."):
            run, _ = ask("recent sales", clarify(message))
            self.assertEqual((run.outcome, run.planner_message), ("failed", ""))
            self.assertIn("has not seen any results", run.rejected_material[0].reason)
            self.assertNotIn(message, render_html(run))
        self.assertEqual(ask("orders over $5,000 recently", clarify("Over $5,000 in which period of 2025?"))[0].outcome, "clarify")

    def test_ordinary_questions_are_not_mistaken_for_those(self):
        for question, step in (("update me on Q3 2025 sales", measure(period="2025-Q3")), ("what did the store sell in 2025", measure(period="2025")),
                               ("gross sales revenue in 2025", measure(period="2025"))):
            self.assertEqual(ask(question, steps(step))[0].outcome, "answered", question)

    def test_words_without_a_match_are_shown(self):
        run, _ = ask("sales of glittery things in 2025", steps(measure(period="2025")))
        self.assertIn("do not reflect them: “glittery”", " ".join(run.interpretation))

    def test_invalid_replies_fail_without_a_query(self):
        good = json.dumps(steps(measure(period="2025")))
        for label, reply in {
            "not JSON": "Sales were $5", "reasoning first": f"<think>hm</think>{good}", "prose after": f"{good} Done.",
            "repeated field": good.replace('"reading"', '"action": "refuse", "reading"'), "list": "[]",
            "extra field": {**steps(measure(period="2025")), "summary": "x"}, "no steps": steps(),
            "five steps": steps(*[measure(period="2025")] * 5), "unknown tool": steps({"tool": "shell", "sql": "ls"}),
            "extra step field": steps({**measure(period="2025"), "x": 1}), "bad metric": steps(measure(metric="profit")),
            "bad filter": steps(measure(filters=["region: Moon"])), "bad group": steps(measure(group_by=["email"])),
            "bad top": steps(measure(rank="highest", top=True)), "bad period": steps(measure(period="last_quarter")),
            "list metric": steps(measure(metric=["orders"])), "step is text": steps("measure"),
            "overlap": steps(compare("2025", "2025-Q4")), "long reading": {**steps(measure()), "reading": "x" * 301}, "no measure text": steps(measure(period="2025"), measures={"": "orders"}),
            "unknown meaning": steps(measure(period="2025"), measures={"sales": "profit"}), "old form": {"reading": "r", "action": "analyze", "steps": [measure(period="2025")]},
            "action": {**clarify(), "action": "answer"}, "question with a plan": {**clarify(), "steps": [measure(period="2025")]}, "cut off": good[:-3],
        }.items():
            with self.subTest(label):
                run, _ = ask("sales in 2025", reply)
                self.assertEqual((run.outcome, run.queries, run.claims), ("failed", [], []))

    def test_direct_mode_has_one_step_and_fewer_tools(self):
        for reply in (steps(compare("2024", "2025")), steps(measure(period="2025"), measure(period="2025"))):
            run, _ = ask("sales in 2024 and 2025", reply, mode="direct")
            self.assertEqual((run.outcome, run.queries), ("failed", []))

    def test_forbidden_sql_is_rejected_and_never_repaired(self):
        for text in ("DROP TABLE orders", "SELECT * FROM sqlite_master", "SELECT load_extension('x')"):
            run, model = ask("anything unusual?", steps(sql(text)))
            self.assertEqual((run.outcome, run.repairs, len(model.asked)), ("rejected", 0, 1), text)

    def test_repairs_are_limited_and_keep_the_conditions(self):
        wrong = "SELECT COUNT(*) AS n FROM orders WHERE order_day >= '2025-01-01' AND order_day < '2026-01-01'"
        right = wrong.replace("order_day", "order_date")
        run, model = ask("anything in 2025", steps(sql(wrong)), {"sql": right})
        self.assertEqual((run.outcome, run.repairs, len(model.asked), model.started), ("answered", 1, 2, 1))
        run, _ = ask("anything in 2025", steps(sql(wrong)), {"sql": "SELECT COUNT(*) AS n FROM orders"})
        self.assertNotEqual(run.outcome, "answered")
        run, model = ask("anything in 2025", steps(sql(wrong)), {"sql": wrong + " "}, {"sql": wrong + "  "}, {"sql": right})
        self.assertNotEqual(run.outcome, "answered")
        self.assertLessEqual(len(model.asked), 3)

    def test_a_model_failure_is_a_failed_run(self):
        run, _ = ask("sales in 2025", ModelError("the local model did not finish within 120 seconds"))
        self.assertEqual((run.outcome, run.queries), ("failed", []))
        self.assertIn("did not finish", run.message)

    def test_hostile_question_text_stays_text(self):
        run, _ = ask("sales of <img src=x> in 2025", steps(measure(period="2025")))
        self.assertNotIn("<img", render_fragment(run))


MEASURES = {"gross_sales_cents": "total gross sales", "units": "units sold", "orders": "order count",
            "average_order_value_cents": "average order value", "customers": "number of customers"}
AMOUNTS = {"gross_sales_cents": "$64,233.75", "units": "1,309", "orders": "271",
           "average_order_value_cents": "$237.02", "customers": "92"}
REPORTED = ("For Q4 2025, show total gross sales, units sold, order count, average order value, "
            "and number of customers.")
# Each question, and the first letters of the measures that it asks for (x: another average).
WORDINGS = (
    ("gross sales for orders in Q4 2025", "s"),
    ("average order value in 2025", "a"),
    ("orders and units in 2025", "ou"),
    ("how many orders and units did we sell in Q4 2025?", "ou"),
    ("show gross sales for orders with exactly two units in Q4 2025", "s"),
    ("units sold to customers in the West", "u"),
    ("what did customers in the South buy most in 2025?", ""),
    ("who are our five biggest customers?", ""),
    ("which region had the most customers", "c"),
    ("which two regions had the fewest orders", "o"),
    ("how many orders did customers place in 2025", "o"),
    ("sales, orders and customers in 2025", "soc"),
    ("sales/orders/customers for 2025", "soc"),
    ("gross sales & units for 2025", "su"),
    ("gross sales as well as the number of customers", "sc"),
    ("top 3 products by units in 2025", "u"),
    ("rank regions by orders", "o"),
    ("how many Headphones did we sell in 2025?", "u"),
    ("how much did customers spend and how many orders did they place", "so"),
    ("how much did we sell and how many units", "su"),
    ("figures for orders in Q4 2025", "o"),
    ("give me figures for orders, units and gross sales", "sou"),
    ("what was an order worth on average in 2024", "a"),
    ("average value of our orders and the number of customers", "ca"),
    ("total value of orders in 2025", "s"),
    ("units and average order value", "ua"),
    ("what were total orders, total customers and total units", "ocu"),
    ("average units per order in 2025", "ux"),
    ("how many customers bought Webcams in 2025", "c"),
    ("count of distinct customers and order volume", "oc"),
    ("did orders or customers grow in 2025", "oc"),
    ("how did orders change in 2025", "o"),
    ("sales in units for 2025", "su"),
    ("gross sales from orders placed by customers in the West", "s"),
    ("customer count plus AOV plus quantity sold", "cua"),
    ("sales by region and orders by region", "so"),
    ("number of customer orders", "o"),
    ("monthly sales, with units and orders", "suo"),
    ("how many of our customers ordered in May 2025", "c"),
    ("for orders in Q4 2025, show gross sales", "s"),
    ("orders, sales", "so"),
    ("how is the business doing", ""),
    ("gross sales for orders/customers in 2025", "soc"),
    ("show me sales alongside orders by month", "so"),
    ("how many items were sold and how much did we earn", "us"),
    ("I want to know our sales, how many orders there were, and the AOV for Q4 2025", "soa"),
    ("Give me the number of orders and customers in Q4 2025", "oc"),
    ("Units, orders and sales by category for 2025", "uos"),
    ("How many orders were placed and by how many customers?", "oc"),
    ("How many customers placed orders in Q4 2025?", "c"),
    ("How many customers and orders did the West have in 2025?", "co"),
    ("Total sales plus total number of units sold in August 2025", "su"),
    ("Show the order count together with gross sales", "os"),
    ("What were our sales and the number of buyers in 2025?", "sc"),
    ("Sales in Q4 2025, and how many people bought something", "sc"),
    ("number of sales and units", "su"),
    ("Which product sold the most units in 2025?", "u"),
    ("Which customers placed the most orders in 2025?", "o"),
    ("Which customers spent the most in 2025?", "s"),
    ("Give me the top 5 customers by gross sales", "s"),
    ("What is the average order value and total sales per region", "as"),
    ("How many units per customer", "u"),
    ("the mean order value and order total", "ao"),
    ("How much revenue came from gross sales of Webcams", "s"),
    ("gross sales and customers who bought Headphones", "sc"),
    ("Number of transactions in Q4 2025", "o"),
    ("purchases and customers in Q4 2025", "oc"),
    ("sales vs orders in Q4 2025", "so"),
    ("sales, units; customers", "suc"),
    ("Quantity and gross sales for Furniture", "us"),
    ("how many orders, how many units, how many customers", "ouc"),
    ("orders count and customers count for 2025", "oc"),
    ("amount sold and number of orders", "so"),
    ("Show customers, orders", "co"),
    ("gross sales per order and orders", "ao"),
    ("how big was the average order and how many orders were there", "ao"),
    ("How did the customers in the East do? sales only", "sc"),
    ("sales of orders with more than 3 units", "s"),
    ("Units sold in orders from West customers", "u"),
    ("What did we make in gross sales in Q4 2025 and from how many customers?", "sc"),
    ("Report orders and sales for Electronics in 2025", "os"),
    ("Compare the number of units with the number of orders in 2025", "uo"),
    ("In 2025, what were the units, the customers and the sales?", "ucs"),
    ("Average basket size and customer count in May 2025", "ac"),
    ("How many orders came from the West in 2025?", "o"),
    ("How many units went to customers in the North?", "u"),
    ("Tell me about sales and customers in Q4 2025", "sc"),
    ("Show me the customers, the orders and the units", "cou"),
    ("Which category has the lowest average order value?", "a"),
    ("Gross sales for customers in the East in 2025", "s"),
    ("What is the total of orders and units for Q4 2025", "ou"),
    ("Orders per month and customers per month in 2025", "oc"),
    ("Did units go up from Q3 to Q4 2025", "u"),
    ("How many Webcams and Keyboards were sold, and for how much money", "us"),
    ("Order numbers, unit numbers, sales numbers", "ous"),
    ("Can I see the units sold by product, plus customers by region", "uc"),
    ("gross sales (and orders) for Q4 2025", "so"),
    ("I need three things: sales, orders, customers", "soc"),
    ("How many distinct customers and how many distinct orders", "co"),
    ("What was the average sale in 2025", "x"),
    ("Gross sales by region along with each region's order count", "so"),
    ("List customers with their number of orders", "co"),
    ("How many orders had two units in 2025", "o"),
)


def figures(*metrics):
    return steps(*(measure(metric=metric, period="2025-Q4") for metric in metrics),
                 reading="Every requested figure is included.")


def show(metrics):
    return f"For Q4 2025, show {', '.join(MEASURES[metric] for metric in metrics)}."


class CompleteAnswerTests(unittest.TestCase):
    """An answer must not leave out a requested measure."""

    def assert_declined(self, run):
        self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
        self.assertIn("Nothing was calculated", run.planner_message)

    def test_requested_measures_are_found(self):
        letters = {"s": "gross_sales_cents", "o": "orders", "u": "units", "c": "customers",
                   "a": "average_order_value_cents", "x": "other_average"}
        for question, expected in WORDINGS:
            with self.subTest(question):
                self.assertEqual(set(requested(question)), {letters[letter] for letter in expected})

    def test_leaving_out_any_measure_is_not_an_answer(self):
        for size in (2, 3, 4):
            for asked in combinations(MEASURES, size):
                for left_out in asked:
                    with self.subTest(asked=asked, left_out=left_out):
                        run, _ = ask(show(asked), figures(*(m for m in asked if m != left_out)))
                        self.assert_declined(run)
                        self.assertIn("no checked figure for", run.planner_message)

    def test_complete_plans_still_answer(self):
        for size in (1, 2, 3, 4):
            for asked in combinations(MEASURES, size):
                with self.subTest(asked=asked):
                    run, _ = ask(show(asked), figures(*asked))
                    self.assertEqual((run.outcome, len(run.claims)), ("answered", size))
                    for metric, claim in zip(asked, run.claims):
                        self.assertIn(AMOUNTS[metric], claim.text)

    def test_more_measures_than_steps_are_asked_about(self):
        run, model = ask(REPORTED, figures(*list(MEASURES)[:4]))
        self.assert_declined(run)
        self.assertEqual(run.usage["model_calls"], 1)
        for part in (*("gross sales", "number of customers"), "at most 4", "Which ones"):
            self.assertIn(part, run.planner_message)
        run, model = ask("orders and units in Q4 2025", figures("orders"), mode="direct")
        self.assert_declined(run)
        self.assertIn("agent mode", run.planner_message)

    def test_sql_from_the_model_does_not_count(self):
        own = sql("SELECT COUNT(*) AS units, 1 AS customers FROM orders "
                  "WHERE order_date >= '2025-10-01' AND order_date < '2026-01-01'")
        region = measure(group_by=["region"], period="2025-Q4")
        for question, reply in (
            ("orders and units in Q4 2025", steps(measure(metric="orders", period="2025-Q4"), own)),
            ("number of customers in Q4 2025", steps(own)),
            ("sales by region without West in Q4 2025", steps(region, own)),
            ("sales by region over $5,000 in Q4 2025", steps(region, own)),
        ):
            with self.subTest(question):
                self.assert_declined(ask(question, reply)[0])
        run, _ = ask("orders and units in Q4 2025", steps(measure(metric="orders", period="2025-Q4"), own))
        self.assertIn("no checked figure for units sold", run.planner_message)

    def test_shares_and_comparisons_count_only_as_sales(self):
        share = {"tool": "share_of_sales", "metric": "gross_sales_cents", "dimension": "region", "period": "2025-Q4"}
        for question, reply in (
            ("what share of orders came from each region in Q4 2025", steps(share)),
            ("how did sales and orders change from Q3 2025 to Q4 2025", steps(compare("2025-Q3", "2025-Q4"))),
        ):
            with self.subTest(question):
                self.assert_declined(ask(question, reply)[0])

    def test_all_outputs_agree_that_there_is_no_answer(self):
        asked = ("orders", "customers")
        run, _ = ask(show(asked), figures("orders"))
        visitor = Visitor(web.App(PORT, planner=web.PlannerChoice(
            "Local LLM", lambda: LocalPlanner(Scripted(figures("orders")), INSTALLED))))
        status, data = visitor.ask(show(asked))
        self.assertEqual(status, 200)
        trace = run.to_dict()
        self.assertEqual((trace["outcome"], trace["queries"], trace["claims"]), ("clarify", [], []))
        for shown in (render_text(run), render_html(run), json.dumps(data)):
            self.assertIn("Needs clarification", shown)
            self.assertIn("number of customers", shown)
            self.assertNotIn("271", shown)


# Each question, and its figures: a measure, then its groups. "?" means that the pairing is unclear.
PAIRINGS = (
    ("Give me the number of orders per region and the gross sales per category in 2025", "o/region s/category"),
    ("Break down units sold and gross sales by product", "s/product u/product"),
    ("For every category, how many orders and how many customers were there in 2025?", "c/category o/category"),
    ("Gross sales per month and orders per month for the West region", "o/month s/month"),
    ("Average order value by region, plus total customers", "a/region c"),
    ("Average order value by region, plus customers", "?"),
    ("Sales by region. Orders by category.", "o/category s/region"),
    ("What were gross sales in each region, and how many orders did each region have?", "o/region s/region"),
    ("Sales and orders in Q4 2025", "o s"),
    ("By category, show sales; by region, show orders", "o/region s/category"),
    ("Which customers placed the most orders and spent the most?", "?"),
    ("Sales by region and month, and orders by category", "o/category s/month+region"),
    ("Units by product with overall gross sales", "s u/product"),
    ("Overall gross sales and units by product", "?"),
    ("Overall sales and overall orders by region", "?"),
    ("Gross sales overall and units by product", "s u/product"),
    ("Quarterly units and quarterly orders in 2025", "o/quarter u/quarter"),
    ("Sales for Electronics by region and units for Electronics by region", "s/region u/region"),
    ("sales by region and by category", "s/category+region"),
    ("orders by region and the total", "o o/region"),
    ("gross sales by region and in total", "s s/region"),
    ("How many units did each product sell and what were total sales", "s u/product"),
    ("Sales, orders and units across regions in 2025", "o/region s/region u/region"),
    ("Total gross sales and total orders by region", "o/region s/region"),
    ("sales/orders by region", "o/region s/region"),
    ("orders by region, sales by region, customers overall", "c o/region s/region"),
    ("compare categories by units and sales", "s/category u/category"),
    ("top five customers by gross sales", "s/customer"),
    ("Show units for products in each region and sales by region", "s/region u/product+region"),
    ("Show the regional split of gross sales", "s/region"),
    ("For each month show sales and for each region show orders", "o/region s/month"),
    ("Customers by region and orders overall by month", "c/region o/month"),
    ("Per-region sales and orders", "o/region s/region"),
    ("Sales by year and orders by region", "o/region s/year"),
    ("Daily orders in August 2025", "o/day"),
    ("List units for each product and the number of buyers for each region", "c/region u/product"),
    ("I want sales by category. I also want orders by month.", "o/month s/category"),
    ("How do regions compare on sales, orders and average order value?", "a/region o/region s/region"),
    ("Sales by product; total units", "s/product u"),
    ("Total units; sales by product", "?"),
    ("Orders for every region and every category", "o/category+region"),
    ("Which category sold the most units, and which region had the most orders?", "o/region u/category"),
    ("What is the AOV per month, and what is the AOV overall?", "a a/month"),
    ("Show customers per region and sales per customer", "c/region s/customer"),
    ("Gross sales by customer and number of orders by customer", "o/customer s/customer"),
    ("sales and units by region and month", "s/month+region u/month+region"),
    ("Region-wise sales and orders", "o/region s/region"),
    ("number of orders, broken down by category and region, plus overall sales", "o/category+region s"),
    ("Show me monthly sales plus the total number of orders", "?"),
    ("Sales by region in Q3 2025 and orders by region in Q3 2025", "o/region s/region"),
    ("How much did each region sell and how many orders did each category have", "o/category s/region"),
    ("Give me regional sales, categories by units", "s/region u/category"),
    ("sales by region and average order value overall", "a s/region"),
    ("units by category in total and orders by region", "o/region u/category"),
)
LETTERS = {"s": "gross_sales_cents", "o": "orders", "u": "units", "c": "customers",
           "a": "average_order_value_cents"}


def by(plan):
    """A reply such as "s/region o": sales by region, and orders without a group."""
    items = []
    for part in plan.split():
        letter, _, groups = part.partition("/")
        items.append(measure(metric=LETTERS[letter], period="2025-Q4", group_by=groups.split("+") if groups else []))
    return {**steps(*items), "reading": "Every figure is shown by every requested group."}


class GroupedAnswerTests(unittest.TestCase):
    """Each measure must be shown for its own groups."""

    REGION_REGION = "For Q4 2025, show gross sales by region and order count by region."
    REGION_CATEGORY = "For Q4 2025, show gross sales by region and order count by category."

    def assert_declined(self, run):
        self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))
        self.assertIn("Nothing was calculated", run.planner_message)

    def test_measures_are_paired_with_their_groups(self):
        names = {column: letter for letter, column in LETTERS.items()}
        for question, expected in PAIRINGS:
            with self.subTest(question):
                request = read(question)
                found = " ".join(sorted(
                    names[f.column] + ("/" + "+".join(sorted(f.groups)) if f.groups else "") for f in request.figures))
                self.assertEqual("?" if request.unclear else found, expected)

    def test_wrong_or_missing_groups_are_not_an_answer(self):
        shared = "Show units and orders for each region in Q4 2025"
        for question, plans in (
            (self.REGION_REGION, ("s/region o", "s o/region", "s/region o/category", "s/category o/region")),
            (self.REGION_CATEGORY, ("s/category o/region", "s/region o/region", "s/region o", "s o/category",
                                    "s/region+category o/region+category")),
            (shared, ("u/region o", "u o/region", "u o", "u/region o/product")),
            ("Gross sales by region and overall order count in Q4 2025", ("s/region o/region", "s o")),
            ("Gross sales by region and category in Q4 2025", ("s/region", "s/category", "s/region o/category")),
            ("Order count by region in Q4 2025", ("o", "o s/region", "o/region+category")),
            ("Order count by region and overall in Q4 2025", ("o/region", "o")),
            ("Gross sales by year in Q4 2025", ("s", "s/month")),
        ):
            for plan in plans:
                with self.subTest(question, plan=plan):
                    self.assert_declined(ask(question, by(plan))[0])

    def test_right_groups_are_answered(self):
        for question, plan in (
            (self.REGION_REGION, "s/region o/region"), (self.REGION_REGION, "o/region s/region"),
            (self.REGION_CATEGORY, "s/region o/category"),
            ("Show units and orders for each region in Q4 2025", "u/region o/region"),
            ("Gross sales by region and overall order count in Q4 2025", "s/region o"),
            ("Gross sales by region and category in Q4 2025", "s/region s/category"),
            ("Gross sales by region and category in Q4 2025", "s/region+category"),
            ("Order count by region in Q4 2025", "o/region"),
            ("Order count by region and overall in Q4 2025", "o/region o"),
            ("Orders by category for the West region in Q4 2025", None),
        ):
            with self.subTest(question, plan=plan):
                reply = by(plan) if plan else steps(measure(
                    metric="orders", period="2025-Q4", group_by=["category"], filters=["region: West"]))
                run, _ = ask(question, reply)
                self.assertEqual((run.outcome, run.planner_message), ("answered", ""))

    def test_unclear_pairings_are_asked_about(self):
        for question in ("Gross sales by region and orders in Q4 2025", "Monthly gross sales and orders by region in Q4 2025",
                         "Overall gross sales and orders by region in Q4 2025", "Total units and gross sales by region in Q4 2025"):
            with self.subTest(question):
                run, _ = ask(question, by("s/region o"))
                self.assert_declined(run)
                self.assertIn("which figures you want for each group", run.planner_message)

    def test_sql_from_the_model_does_not_count_as_a_group(self):
        reply = by("s/region o")
        reply["steps"].append(sql(
            "SELECT c.region, COUNT(*) AS orders FROM orders o JOIN customers c USING (customer_id) "
            "WHERE o.order_date >= '2025-10-01' AND o.order_date < '2026-01-01' GROUP BY c.region"))
        self.assert_declined(ask(self.REGION_REGION, reply)[0])

    def test_a_list_cut_to_its_top_is_not_the_whole_list(self):
        cut = steps(measure(metric="orders", period="2025-Q4", group_by=["region"], rank="highest", top=1))
        self.assert_declined(ask("Order count by region in Q4 2025", cut)[0])
        self.assertEqual(ask("Which region had the most orders in Q4 2025?", cut)[0].outcome, "answered")

    def test_all_outputs_agree(self):
        run, _ = ask(self.REGION_REGION, by("s/region o"))
        visitor = Visitor(web.App(PORT, planner=web.PlannerChoice(
            "Local LLM", lambda: LocalPlanner(Scripted(by("s/region o")), INSTALLED))))
        status, data = visitor.ask(self.REGION_REGION)
        trace = run.to_dict()
        self.assertEqual((status, trace["outcome"], trace["queries"], trace["claims"]), (200, "clarify", [], []))
        for shown in (render_text(run), render_html(run), json.dumps(data)):
            self.assertIn("does not show number of orders by region", shown)
            self.assertNotIn("$", shown)
            self.assertNotIn("271", shown)


# Each question, and its figures with their kinds. "?" means that DataPilot asks.
KINDS = (
    ("What share of gross sales came from each region in Q4 2025?", "s/region:share"),
    ("What portion of 2025 sales did the West generate?", "s:share"),
    ("Show sales per region in % for 2025", "s/region:share"),
    ("Which category makes up most of our sales in 2025?", "s/category:share"),
    ("Gross sales by region relative to the total in 2025", "s/region:share"),
    ("Can you share gross sales by region for 2025?", "s/region"),
    ("What percentage did gross sales drop from Q3 2025 to Q4 2025?", "s:change"),
    ("Compare gross sales in Q3 and Q4 2025.", "s:change"),
    ("How did units change between Q3 2025 and Q4 2025?", "u:change"),
    ("Q4 2025 gross sales compared with the previous quarter", "s:change"),
    ("Which regions declined between Q3 2025 and Q4 2025?", "-/region:change"),
    ("Show the sales trend by month in 2025", "s/month"),
    ("Show 2024 and 2025 gross sales side by side", "s"),
    ("Compare regions by gross sales in Q4 2025", "s/region"),
    ("Show gross sales by region for the most recent quarter.", "s/region"),
    ("Which region had the highest gross sales in the most recent quarter?", "s/region:highest"),
    ("Show the most recent quarter's top 2 categories by units", "u/category:highest2"),
    ("Top ten products by units in 2025", "u/product:highest10"),
    ("Which two regions had the fewest orders in Q4 2025?", "o/region:lowest2"),
    ("The best three months for gross sales in 2025", "s/month:highest3"),
    ("Show the top and bottom 3 products by units in 2025", "u/product:highest3 u/product:lowest3"),
    ("The 3 customers with the most orders in 2025", "o/customer:highest3"),
    ("Which customer spent the most in 2025?", "s/customer:highest"),
    ("Rank regions by gross sales in 2025", "s/region"),
    ("List products by units from highest to lowest in 2025", "u/product"),
    ("At least how many orders were there in 2025?", "o"),
    ("Third-best product by units in 2025", "?"),
    ("Top product in each region by units in 2025", "?"),
    ("Top 3 regions and top 5 products by gross sales in 2025", "?"),
    ("Top 3 products by gross sales and their share in Q4 2025", "?"),
    ("Compare gross sales in Q3 and Q4 2025 and show each region's share", "?"),
    ("Compare gross sales in Q3 and Q4 2025 and show orders by region", "?"),
    ("Number of customers and the most orders by region in 2025", "?"),
)


def top(count, group="product", rank="highest", **changes):
    return measure(**{"period": "2025-Q4", "group_by": [group], "rank": rank, "top": count, **changes})


class AnalysisKindTests(unittest.TestCase):
    """Shares, comparisons and rankings must not be replaced by another kind of figure."""

    SHARE = "What share of gross sales came from each region in Q4 2025?"
    RECENT = "Show gross sales by region for the most recent quarter."
    TOP = "Show the top 3 products by gross sales in Q4 2025."
    COMPARE = "Compare gross sales in Q3 and Q4 2025."
    HALF = "2025-07-01 to 2025-12-31"

    def assert_declined(self, run):
        self.assertEqual((run.outcome, run.queries, run.claims), ("clarify", [], []))

    def by_region(self, **changes):
        return measure(**{"period": "2025-Q4", "group_by": ["region"], **changes})

    def share(self, dimension="region", period="2025-Q4"):
        return {"tool": "share_of_sales", "metric": "gross_sales_cents", "dimension": dimension, "period": period}

    def test_the_kind_of_each_figure_is_found(self):
        letters = {column: letter for letter, column in LETTERS.items()} | {"": "-"}
        for question, expected in KINDS:
            with self.subTest(question):
                mentions = find(question, DEMO)
                request = read(question, len(mentions.periods) > 1, mentions.one_before)
                found = " ".join(sorted(
                    letters[f.column] + ("/" + "+".join(sorted(f.groups)) if f.groups else "")
                    + ("" if f.kind == "amount" else f":{f.kind}{f.count or ''}") for f in request.figures))
                self.assertEqual("?" if request.unclear else found, expected)

    def test_another_kind_of_figure_is_not_an_answer(self):
        west_east = ["region: West", "region: East"]
        for question, *plans in (
            (self.SHARE, [self.by_region()], [self.share("category")], [top(1, "region")],
             [self.by_region(), self.share("category")], [compare("2025-Q3", "2025-Q4", "region")]),
            (self.RECENT, [top(1, "region", period="latest_quarter")], [top(4, "region", period="latest_quarter")]),
            (self.TOP, [top(1, rank="lowest")], [top(3, rank="lowest")], [top(1)], [top(5)],
             [measure(period="2025-Q4", group_by=["product"])], [top(3, "category")], [top(3, metric="units")]),
            ("Top and bottom 3 products by units in Q4 2025", [top(3, metric="units")],
             [top(3, metric="units"), top(1, rank="lowest", metric="units")]),
            (self.COMPARE, [measure(period=self.HALF)], [self.by_region(period=self.HALF)]),
            ("What was the percentage change in gross sales from Q3 2025 to Q4 2025?",
             [self.share(period=self.HALF)], [measure(period=self.HALF)]),
            ("Compare gross sales by region between Q3 2025 and Q4 2025", [compare("2025-Q3", "2025-Q4")],
             [compare("2025-Q3", "2025-Q4", "category")], [self.by_region(period=self.HALF)]),
            ("Why did gross sales fall in Q4 2025?", [measure(period="2025-Q4")], [self.share()]),
            ("Show gross sales in Q3 and Q4 2025", [measure(period=self.HALF)]),
            ("Show gross sales in Q3 and Q4 2025 combined", [compare("2025-Q3", "2025-Q4")]),
            ("Did the West sell more than the East in Q4 2025?", [measure(period="2025-Q4", filters=west_east)]),
            ("Compare West and East gross sales in Q4 2025", [measure(period="2025-Q4", filters=west_east)]),
            ("Rank regions by gross sales in Q4 2025", [measure(period="2025-Q4")], [top(1, "region")]),
            ("Show total gross sales in Q4 2025", [top(1, "region")]),
            ("Who are the top 10 customers in Q4 2025?", [top(3, "customer")]),
            ("How did the regions do in Q4 2025?", [top(1, "region")]),
            ("By region show gross sales, and by category show the highest units in Q4 2025",
             [top(3, "region"), top(1, "category", metric="units")]),
            ("Show the top 30 products by gross sales in Q4 2025", [top(20)]),
        ):
            for plan in plans:
                with self.subTest(question, plan=plan):
                    self.assert_declined(ask(question, steps(*plan))[0])

    def test_the_right_kind_is_answered(self):
        for question, *plans in (
            (self.SHARE, [self.share()]),
            ("Show gross sales by region and each region's share of gross sales in Q4 2025", [self.share()]),
            (self.RECENT, [self.by_region(period="latest_quarter")]),
            ("Which region had the highest gross sales in the most recent quarter?",
             [top(1, "region", period="latest_quarter")]),
            (self.TOP, [top(3)]),
            ("Top and bottom 3 products by units in Q4 2025",
             [top(3, metric="units"), top(3, rank="lowest", metric="units")]),
            ("Top 10 regions by orders in Q4 2025", [top(10, "region", metric="orders")]),  # there are fewer
            (self.COMPARE, [compare("2025-Q3", "2025-Q4")], [compare("2025-Q3", "2025-Q4", "region")]),
            ("What was the percentage change in gross sales from Q3 2025 to Q4 2025?", [compare("2025-Q3", "2025-Q4")]),
            ("Why did gross sales fall in Q4 2025?", [compare("2025-Q3", "2025-Q4", "region", "category")]),
            ("Show gross sales in Q3 and Q4 2025 combined", [measure(period=self.HALF)]),
            ("Show gross sales by month for Q3 and Q4 2025", [measure(period=self.HALF, group_by=["month"])]),
            ("Did the West sell more than the East in Q4 2025?",
             [self.by_region(filters=["region: West", "region: East"])]),
            ("Rank regions by gross sales in Q4 2025", [self.by_region()]),
            ("How did the regions do in Q4 2025?", [self.by_region()]),
            ("By region show gross sales, and by category show the highest units in Q4 2025",
             [self.by_region(), top(1, "category", metric="units")]),
            ("Customers with the most orders in Q4 2025", [top(3, "customer", metric="orders")]),
        ):
            for plan in plans:
                with self.subTest(question, plan=plan):
                    run, _ = ask(question, steps(*plan))
                    self.assertEqual((run.outcome, run.planner_message), ("answered", ""))

    def test_sql_and_descriptions_from_the_model_do_not_count(self):
        shares = sql("SELECT region, 25.0 AS share_percent FROM customers "
                     "WHERE '2025-10-01' < '2026-01-01' GROUP BY region")
        for question, plan in ((self.SHARE, [self.by_region(), shares]), (self.SHARE, [shares]),
                               (self.TOP, [measure(period="2025-Q4", group_by=["product"]), shares])):
            with self.subTest(question, plan=len(plan)):
                reply = {**steps(*plan), "reading": "Exactly the requested percentage shares and top 3."}
                self.assert_declined(ask(question, reply)[0])

    def test_unclear_and_unsupported_kinds_are_asked_about(self):
        for question, message in (
            ("What share of customers came from each region in Q4 2025?", "available only for gross sales, units and orders"),
            ("Compare average order value in Q3 and Q4 2025.", "available only for gross sales, units and orders"),
            ("What share of orders came from each product in Q4 2025?", "by region only"),
            ("Compare gross sales in Q3 and Q4 2025 and show orders by region", "one of them at a time"),
            ("Top 3 regions and top 5 products by gross sales in Q4 2025", "one ranking at a time"),
        ):
            with self.subTest(question):
                run, _ = ask(question, steps(measure(period="2025-Q4")))
                self.assert_declined(run)
                self.assertIn(message, run.planner_message)

    def test_all_outputs_agree(self):
        reply = steps(self.by_region())
        run, _ = ask(self.SHARE, reply)
        visitor = Visitor(web.App(PORT, planner=web.PlannerChoice(
            "Local LLM", lambda: LocalPlanner(Scripted(reply), INSTALLED))))
        status, data = visitor.ask(self.SHARE)
        trace = run.to_dict()
        self.assertEqual((status, trace["outcome"], trace["queries"], trace["claims"]), (200, "clarify", [], []))
        for shown in (render_text(run), render_html(run), json.dumps(data)):
            self.assertIn("does not show percentage shares of gross sales by region", shown)
            self.assertNotIn("$", shown)


def chat(**changes):
    return {"model": "test:1b", "done": True, "done_reason": "stop", "prompt_eval_count": 7, "eval_count": 3,
            "message": {"role": "assistant", "content": "{}"}, **changes}


TAG = {"name": "test:1b", "model": "test:1b", "digest": DIGEST, "details": {"quantization_level": "Q4_K_M"}}


class FakeServer(ThreadingHTTPServer):
    """Answers like Ollama. ``replies`` maps a path to JSON, bytes or a function."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FakeHandler)
        self.seen = []
        self.replies = {
            "/api/status": {"cloud": {"disabled": True}}, "/api/tags": {"models": [TAG]},
            "/api/version": {"version": "0.0.0"}, "/api/chat": chat(),
        }


class FakeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        size = int(self.headers.get("Content-Length") or 0)
        self.server.seen.append((self.path, dict(self.headers), self.rfile.read(size)))
        reply = self.server.replies.get(self.path)
        if callable(reply):
            try:
                reply(self)
            except OSError:  # the client has gone, as it should
                pass
            return
        self.send(200, reply if isinstance(reply, bytes) else json.dumps(reply).encode())

    do_POST = do_GET

    def send(self, status, body, **headers):
        self.send_response(status)
        for name, value in {"Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def model(self, seconds=5.0):
        return LocalModel("test:1b", self.server.server_port, seconds)

    def complete(self, seconds=5.0):
        return self.model(seconds).complete("rules", "question", {"type": "object"})

    def test_request_and_reply(self):
        self.assertEqual(self.model().check(), INSTALLED)
        self.assertEqual(self.complete(), Reply("{}", 7, 3))
        path, headers, body = self.server.seen[-1]
        sent = json.loads(body)
        self.assertEqual(path, "/api/chat")
        self.assertEqual((sent["think"], sent["stream"], sent["truncate"]), (False, False, False))
        self.assertEqual((sent["options"]["num_ctx"], sent["format"]), (9216, {"type": "object"}))
        self.assertLessEqual(sent["options"]["num_predict"], 1536)
        self.assertNotIn("authorization", {name.lower() for name in headers})

    def test_proxy_and_key_settings_are_ignored(self):
        settings = {name: "http://127.0.0.1:9" for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY")}
        settings.update(OLLAMA_HOST="http://example.com", DATAPILOT_API_KEY="sk-test-invented", OLLAMA_API_KEY="x-invented")
        with mock.patch.dict(os.environ, settings):
            self.assertEqual(self.complete().text, "{}")
        self.assertNotIn("invented", str(self.server.seen))

    def test_the_source_has_no_other_address_and_reads_no_settings(self):
        for name in ("local_model.py", "local_planner.py", "periods.py", "question_check.py", "said.py", "conversation.py"):
            self.assertNotRegex((ROOT / "src/datapilot" / name).read_text(), r"https?://|environ|urllib|subprocess")
        self.assertEqual(local_model.HOST, "127.0.0.1")

    def test_redirects_are_not_followed(self):
        self.server.replies["/api/chat"] = lambda h: h.send(307, b"", Location="/api/version")
        with self.assertRaisesRegex(ModelError, "status 307"):
            self.complete()
        self.assertEqual([path for path, *_ in self.server.seen], ["/api/chat"])

    def test_cloud_and_remote_models_are_refused(self):
        for name in ("qwen3:4b-cloud", "x-cloud:1b", "http://example.com/x", "a/b", "", "../x", "Q W", "x" * 200):
            with self.subTest(name), self.assertRaises(LocalModelUnavailable):
                LocalModel(name)
        for status in ({}, {"cloud": {"disabled": False}}, {"cloud": {"disabled": "true"}}, {"cloud": None}):
            self.server.replies["/api/status"] = status
            with self.subTest(status), self.assertRaisesRegex(LocalModelUnavailable, "cloud"):
                self.model().check()
        self.server.replies["/api/status"] = {"cloud": {"disabled": True}}
        self.server.replies["/api/tags"] = {"models": [{**TAG, "remote_host": "https://ollama.com"}]}
        with self.assertRaisesRegex(LocalModelUnavailable, "another computer"):
            self.model().check()
        self.server.replies["/api/chat"] = chat(remote_model="big")
        with self.assertRaisesRegex(ModelError, "another computer"):
            self.complete()

    def test_a_missing_model_says_what_to_do(self):
        for models in ([], [{**TAG, "name": "test:8b"}], None, "x"):
            self.server.replies["/api/tags"] = {"models": models}
            with self.subTest(models), self.assertRaisesRegex(LocalModelUnavailable, "local_model.sh setup"):
                self.model().check()

    def test_a_stopped_server_says_what_to_do(self):
        closed = FakeServer()
        closed.server_close()
        with self.assertRaisesRegex(LocalModelUnavailable, "local_model.sh serve"):
            LocalModel("test:1b", closed.server_port).check()

    def test_bad_replies_are_refused(self):
        for label, reply in {
            "cut off": chat(done_reason="length"), "not done": chat(done=False), "other model": chat(model="other"),
            "empty": chat(message={"content": " "}), "no text": chat(message={"content": None}), "no message": chat(message=None),
            "not JSON": b"{", "list": b"[]", "deep": b"[" * 100_000, "too long": json.dumps(chat()).encode() + b" " * 1_000_000,
            "error": lambda h: h.send(500, b"{}"), "busy": lambda h: h.send(503, b"{}"),
        }.items():
            self.server.replies["/api/chat"] = reply
            before = len(self.server.seen)
            with self.subTest(label), self.assertRaises(ModelError):
                self.complete()
            self.assertEqual(len(self.server.seen) - before, 1, "it must not try again")

    def test_silent_and_slow_servers_are_stopped_in_time(self):
        def silent(handler):
            time.sleep(1.5)

        def drip(handler):
            handler.send_response(200)
            handler.send_header("Content-Length", "1000")
            handler.end_headers()
            for _ in range(30):
                handler.wfile.write(b" ")
                time.sleep(0.05)

        for reply in (silent, drip):
            self.server.replies["/api/chat"] = reply
            began = time.monotonic()
            with self.subTest(reply.__name__), self.assertRaisesRegex(ModelError, "did not finish"):
                self.complete(0.4)
            self.assertLess(time.monotonic() - began, 1.2, reply.__name__)

    def test_all_requests_for_one_question_share_the_time(self):
        model = self.model(0.2)
        time.sleep(0.25)
        with self.assertRaisesRegex(ModelError, "did not finish"):
            model.complete("s", "u", {})
        self.assertEqual(self.server.seen, [])

    def test_a_long_prompt_is_not_sent(self):
        with self.assertRaisesRegex(ModelError, "too long"):
            self.model().complete("s" * 27_000, "u", {})
        self.assertEqual(self.server.seen, [])

    def test_the_command_line_uses_the_local_server(self):
        self.server.replies["/api/chat"] = chat(message={"content": json.dumps(steps(measure(period="latest_quarter")))})
        with mock.patch.object(LocalModel.__init__, "__defaults__", ("test:1b", self.server.server_port, 5.0)), \
                redirect_stdout(io.StringIO()) as out:
            code = main(["ask", "sales of the recent quarter", "--planner", "local", "--local-model", "test:1b"])
        self.assertEqual(code, 0)
        self.assertIn("$64,233.75", out.getvalue())


class WebTests(unittest.TestCase):
    def visitor(self, make):
        choice = web.PlannerChoice("Local LLM: test:1b", make, 135, "Reader <b>", "About <this>", (("Recent quarter", "Recent?"),))
        return Visitor(web.App(PORT, planner=choice))

    def test_the_page_names_the_planner(self):
        page = self.visitor(lambda: None).page
        for part in ("Local LLM: test:1b", 'name="datapilot-wait" content="135"', "Reader &lt;b&gt;", "About &lt;this&gt;", 'data-question="Recent?"'):
            self.assertIn(part, page)
        self.assertNotIn("{{", page)

    def started_with(self, *options):
        """The page that the command line would serve, without starting a server."""
        with mock.patch("datapilot.__main__.serve", return_value=0) as serve:
            self.assertEqual(main(["web", *options]), 0)
        return Visitor(web.App(PORT, planner=serve.call_args.args[1]))

    def test_the_page_says_first_who_reads_the_question(self):
        """Loading the page must not look for the model, so it cannot claim that it is ready."""
        with mock.patch.object(LocalModel, "_request", side_effect=AssertionError("the model was used")):
            page = self.started_with().page
        self.assertLess(page.index("Local LLM: this page is set up to use qwen3:4b."), page.index('<textarea id="question"'))
        self.assertNotIn("{{", page)
        self.assertRegex(page, r'<label for="mode">Analysis style</label>')
        self.assertIn("checked when you ask", page.replace("\n", " "))

    def test_every_way_to_ask_uses_a_model(self):
        for command in ("web", "ask"):
            with self.subTest(command), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main([command, *(["x"] if command == "ask" else []), "--planner", "offline"])
        with mock.patch("datapilot.__main__.LocalPlanner.ready", side_effect=LocalModelUnavailable("run: X")) as ready, \
                redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["ask", "sales in 2025"]), 2)
        ready.assert_called_once_with("qwen3:4b")
        self.assertIn("run: X", err.getvalue())

    def test_a_question_can_be_answered_in_the_terminal(self):
        model = Scripted(clarify("Which period?"), steps(measure(period="2025-Q4")))
        with mock.patch("datapilot.__main__.LocalPlanner.ready", return_value=LocalPlanner(model, INSTALLED)), \
                mock.patch("sys.stdin.isatty", return_value=True, create=True), \
                mock.patch("builtins.input", side_effect=["Q4 2025"]), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["ask", "total gross sales lately"]), 0)
        self.assertIn("$64,233.75", out.getvalue())

    def test_a_request_cannot_choose_who_reads_the_question(self):
        visitor = self.visitor(lambda: self.fail("a planner was made"))
        for name in ("planner", "model", "provider", "local_model"):
            with self.subTest(name):
                status, data = visitor.ask("sales in 2025", **{name: "offline"})
                self.assertEqual((status, list(data)), (400, ["error"]))

    def test_the_style_does_not_change_who_reads_the_question(self):
        for mode in ("agent", "direct"):
            visitor = self.visitor(lambda: LocalPlanner(Scripted(steps(measure(period="2025-Q4"))), INSTALLED))
            status, data = visitor.ask("total gross sales in Q4 2025", mode=mode)
            self.assertEqual((status, data["outcome"]), (200, "answered"))
            self.assertIn("local:test:1b@", data["html"])
            self.assertIn(f"{mode} mode", data["html"])

    def test_an_answer_names_the_model_and_the_dates(self):
        visitor = self.visitor(lambda: LocalPlanner(Scripted(steps(measure(period="latest_quarter"))), INSTALLED))
        status, data = visitor.ask("show gross sales of recent quarter")
        self.assertEqual(status, 200)
        for part in ("$64,233.75", "2025-10-01 to 2025-12-31", "local:test:1b@aaaaaaaaaaaa"):
            self.assertIn(part, json.dumps(data))

    def test_an_unavailable_model_gives_instructions_and_no_answer(self):
        def make():
            raise LocalModelUnavailable("the local model is not running. In the project folder, run: X")

        visitor = self.visitor(make)
        for _ in range(2):  # the second one shows that the server is not left busy
            status, data = visitor.ask("show gross sales of recent quarter")
            self.assertEqual((status, list(data)), (503, ["error"]))
            self.assertIn("run: X", data["error"])
            self.assertNotIn("$", data["error"])

    def test_start_options(self):
        with mock.patch("datapilot.__main__.serve", return_value=0) as serve:
            self.assertEqual(main(["web"]), 0)
        choice = serve.call_args.args[1]
        self.assertEqual((choice.label, choice.wait_seconds), ("Local LLM: qwen3:4b", 135))
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["web", "--local-model", "x-cloud"]), 2)
        self.assertEqual(err.getvalue().count("\n"), 1)


if __name__ == "__main__":
    unittest.main()
