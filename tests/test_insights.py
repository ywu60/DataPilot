"""The page "Insights": it shows a saved file, and nothing if that file is missing or does not fit."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path

from datapilot import insights
from datapilot.web import App, local_page

GROUP = {"cases": 4, "right": 3, "interval_95": [0.3, 0.95]}
STYLE = {"planner": "local:test", "cases": 8, "right": 6, "answerable": GROUP, "declined": GROUP, "by_type": {"figures": GROUP}, "answers": 4,
         "answers_with_wrong_values": 1, "answers_that_should_not_exist": 0, "needless_questions": 0, "refused_although_answerable": 0,
         "figures_without_evidence": 0, "how_declined": {"refused": 1, "clarify": 3}, "seconds_p50": 9.0, "seconds_p95": 20.0}
DATA = {
    "version": 2, "made_on": "2027-01-01", "inputs": {"artifacts/a.csv": hashlib.sha256(b"a").hexdigest()},
    "source": {"title": "T", "author": "A", "doi": "D", "first": "2009-12-01", "last": "2011-12-09"},
    "reference": {"Gross sales, whole period": 2_000_000.0, "Returns, whole period": -50_000.0, "Net sales, whole period": 1_950_000.0,
                  "Sales invoices, whole period": 1234.0, "Known customers with a purchase": 99.0},
    "sales": {"net_change_pct": 1.8, "known": -100, "australia_change": 10, "australia_largest_pct": 90, "netherlands_largest_pct": 98},
    "customers": {"loyal_customers_pct": 24, "loyal_sales_pct": 69, "lapsing_customers": 5},
    "returns": {"two_largest_pct": 34},
    "months": [["2011-10", 900_000.0], ["2011-11", 1_000_000.0], ["2011-12", 50_000.0]],
    "countries": [["EIRE", 500_000.0], ["Norway", 400.0]], "products": [["CRAFT", 80, 0], ["JAR", 70, 35]],
    "retention": [[1, 21.0], [2, 19.5]],
    "forecast": {"chosen": "Simple", "from": "2011-09-12", "to": "2011-11-28", "band_inside_pct": 72, "errors": [["Simple", 41866.0, 14.6], ["Last week", 64916.0, 22.6]],
                 "weeks": [["2011-10-03", 300_000.0, 250_000.0], ["2011-10-10", 310_000.0, 320_000.0]]},
    "quality": [["sale", 10, "A normal line"]], "raw_lines": 10, "checks": {"rules": 3, "rules_passed": 3, "compared": 1200, "different": 0}, "speed": [["One day", 40.0, 2.0]], "ai": {"agent": STYLE, "direct": STYLE}, "ai_same_questions": {"agent": 7, "direct": 5},
}


class InsightsTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "artifacts").mkdir()
        (self.root / "artifacts/a.csv").write_bytes(b"a")

    def page(self, data: object) -> str:
        (self.root / insights.SNAPSHOT).write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return insights.content(self.root)

    def test_the_figures(self) -> None:
        page = self.page(DATA)
        for part in ("£1.95M", "2.5%", "1,234", "−£50,000", "£1,950,000", "3 of 4", "Simple (chosen)", "£41,866", "36% better", "1,200, 0 different", "40.0 ms"):
            self.assertIn(part, page)
        self.assertNotIn("out of date", page)

    def test_a_missing_file_shows_how_to_make_it_and_no_figures(self) -> None:
        page = insights.content(self.root)
        self.assertIn("analytics.export_insights", page)
        self.assertNotIn("£", page)

    def test_a_damaged_file_shows_no_figures(self) -> None:
        def without(*path):
            data = copy.deepcopy(DATA)
            part = data
            for key in path[:-1]:
                part = part[key]
            del part[path[-1]]
            return data

        broken = ["", "{", "[]", "null", "[" * 100_000, " " * (insights.MAX_BYTES + 1), {**DATA, "version": 1}, without("reference", "Net sales, whole period"),
                  without("ai", "agent", "answerable"), {**DATA, "months": []}, {**DATA, "reference": {**DATA["reference"], "Returns, whole period": -5.0}}, {**DATA, "months": [["2011-10", "1"]]}, {**DATA, "raw_lines": "<b>5</b>"},
                  {**DATA, "inputs": {"../secret": "x"}}, {**DATA, "inputs": {"/etc/hosts": "x"}}]
        for data in broken:
            with self.subTest(str(data)[:60]):
                page = self.page(data)
                self.assertIn("cannot be shown", page)
                self.assertNotIn("£", page)

    def test_changed_or_missing_results_are_named(self) -> None:
        for change in (lambda path: path.write_bytes(b"b"), Path.unlink):
            change(self.root / "artifacts/a.csv")
            page = self.page(DATA)
            self.assertIn("out of date", page)
            self.assertIn("artifacts/a.csv", page)

    def test_text_is_escaped(self) -> None:
        bad = "<script>alert(1)</script>\"'"
        data = copy.deepcopy(DATA)
        data["countries"][0][0] = data["products"][0][0] = data["source"]["title"] = data["quality"][0][2] = bad
        data["forecast"]["errors"][0][0] = data["forecast"]["chosen"] = data["ai"]["agent"]["planner"] = data["months"][0][0] = data["made_on"] = bad
        data["ai"]["agent"]["by_type"] = {bad: GROUP}
        page = self.page(data)
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;", page)

    def test_the_address(self) -> None:
        def unused() -> None:
            raise AssertionError("this page must not use the model")

        app = App(8765, planner=local_page("test", unused, 30))

        def get(method: str = "GET", **changes: str):
            headers = Message()
            for name, value in {"Host": "127.0.0.1:8765", **changes}.items():
                headers[name.replace("_", "-")] = value
            return app.respond(method, "/insights", headers, lambda size: b"")

        reply = get()
        self.assertEqual(reply.status, 200)
        self.assertIn("script-src 'self'", dict(reply.headers)["Content-Security-Policy"])
        self.assertNotIn(b"{{", reply.body)
        self.assertEqual(get("POST").status, 405)
        self.assertEqual(get(Host="example.com").status, 403)
        self.assertEqual(get(Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="cors").status, 403)

    def test_files_are_a_fixed_list_and_missing_ones_are_named(self) -> None:
        place = insights.FILES["retail_report_final.xlsx"][0]
        self.assertIn("Not finished yet", self.page(DATA))
        self.assertNotIn("/files/", self.page(DATA))
        (self.root / place).parent.mkdir(parents=True)
        (self.root / place).write_bytes(b"PK")
        self.assertIn('href="/files/retail_report_final.xlsx"', self.page(DATA))
        self.assertEqual(insights.file("retail_report_final.xlsx", self.root)[0], b"PK")
        for name in ("case_study.txt", "../private-notes.md", "", place, "insights.json"):
            self.assertIsNone(insights.file(name, self.root))

    def test_the_state_of_a_report(self) -> None:
        name, pictures = "retail_report_final.xlsx", insights.REPORTS["retail_report_final.xlsx"]
        places = [self.root / insights.FILES[item][0] for item in (name, *pictures)]
        for path in places:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"report")
        known = hashlib.sha256(b"report").hexdigest()
        entry = {"checked_on": "2027-01-01", "sha256": known, "inputs": {"artifacts/a.csv": hashlib.sha256(b"a").hexdigest()}, "pictures": dict.fromkeys(pictures, known)}

        def state(content: object, item: str = name) -> str:
            (self.root / insights.RECORD).write_text(json.dumps(content), encoding="utf-8")
            return insights.report_states(self.root)[item][0]

        good = {"reports": {name: entry}}
        self.assertEqual([state(good), state(good, pictures[0])], ["current", "current"])
        self.assertIn(">Current<", self.page(DATA))
        places[1].write_bytes(b"another picture")
        self.assertEqual([state(good), state(good, pictures[0]), state(good, pictures[1])], ["current", "changed", "current"])
        for change in (lambda path: path.write_bytes(b"b"), Path.unlink):  # a table changed, then missing
            change(self.root / "artifacts/a.csv")
            self.assertEqual([state(good), state(good, pictures[1])], ["stale", "stale"])
            self.assertIn(">Out of date<", self.page(DATA))
            self.assertNotIn(">Current<", self.page(DATA))
        (self.root / "artifacts/a.csv").write_bytes(b"a")
        places[0].write_bytes(b"edited report")
        self.assertEqual(state(good), "changed")
        places[0].write_bytes(b"report")
        for bad in ([], {}, {"reports": []}, {"reports": {name: {**entry, "inputs": {}}}}, {"reports": {name: {**entry, "inputs": {"../secret": "x"}}}},
                    {"reports": {name: {**entry, "pictures": 5}}}, {"reports": {name: "x"}}):
            with self.subTest(str(bad)[:60]):
                self.assertEqual(state(bad), "unchecked")
                self.assertIn(">Not checked<", self.page(DATA))
        (self.root / insights.RECORD).unlink()
        self.assertEqual(insights.report_states(self.root)[name][0], "unchecked")
        self.assertEqual(state({"reports": {name: {**entry, "checked_on": "<script>"}}}), "current")
        self.assertNotIn("<script>", self.page(DATA))

    def test_the_address_of_a_file(self) -> None:
        app = App(8765, planner=local_page("test", lambda: None, 30))

        def get(path: str, method: str = "GET", **changes: str):
            headers = Message()
            for name, value in {"Host": "127.0.0.1:8765", **changes}.items():
                headers[name.replace("_", "-")] = value
            return app.respond(method, path, headers, lambda size: b"")

        reply = get("/files/case_study.txt")
        self.assertEqual((reply.status, reply.content_type), (200, "text/plain; charset=utf-8"))
        self.assertIn("sandbox", dict(reply.headers)["Content-Security-Policy"])
        for path in ("/files/", "/files/../private-notes.md", "/files/%2e%2e/private-notes.md", "/files/CASE_STUDY.md", "/files/case_study.txt/", "/files//etc/hosts"):
            self.assertEqual(get(path).status, 404, path)
        self.assertEqual(get("/files/case_study.txt", "POST").status, 405)
        self.assertEqual(get("/files/case_study.txt", Host="example.com").status, 403)
        self.assertEqual(get("/files/case_study.txt", Sec_Fetch_Site="cross-site").status, 403)


if __name__ == "__main__":
    unittest.main()
