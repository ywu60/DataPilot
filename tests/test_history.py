"""Saved answers and CSV files: what is kept, who may read it, and that it can be deleted."""

import csv
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import BREAKDOWN, HOST, PORT, UNSUPPORTED, Visitor  # noqa: E402

from stand_in import RULES  # noqa: E402
from datapilot import history, web  # noqa: E402
from datapilot.export import csv_bytes  # noqa: E402
from datapilot.plan import QueryRecord, ShareMeaning  # noqa: E402


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "history"
        self.visitor = self.open()

    def open(self):
        return Visitor(web.App(PORT, history=history.History(self.folder), planner=RULES))

    def list(self, visitor=None):
        return json.loads((visitor or self.visitor).get("/history").body)["answers"]

    def delete(self, what, **changes):
        raw = json.dumps({"delete": what}).encode()
        usual = {"Origin": f"http://{HOST}", "Content-Type": "application/json",
                 "X-DataPilot-Token": self.visitor.token, "Content-Length": str(len(raw))}
        return self.visitor.app.respond("POST", "/history/delete", self.visitor.headers(usual, changes), io.BytesIO(raw).read)

    def test_an_answer_survives_a_restart_unchanged(self):
        _, data = self.visitor.ask(BREAKDOWN)
        files = {name: self.visitor.get(path).body for name, path in data["downloads"].items()}
        later = self.open()
        (about,) = self.list(later)
        self.assertEqual((about["question"], about["dataset"], about["follow_up"]), (BREAKDOWN, "retail-demo", ""))
        kept = json.loads(later.get(f"/history/{about['id']}").body)
        self.assertEqual((kept["html"], kept["conversation"]), (data["html"], None))
        self.assertEqual({name: later.get(path).body for name, path in kept["downloads"].items()}, files)
        self.assertEqual(set(files), {"report.html", "trace.json", "Q1.csv", "Q2.csv"})

    def test_only_answers_are_kept_and_it_can_be_switched_off(self):
        self.visitor.ask(UNSUPPORTED)
        self.assertEqual(self.list(), [])
        off = Visitor(web.App(PORT, planner=RULES))
        off.ask(BREAKDOWN)
        self.assertEqual((off.get("/history").status, self.list()), (404, []))
        self.assertIn('name="datapilot-history" content="off"', off.page)

    def test_answers_can_be_deleted(self):
        for _ in range(3):
            self.visitor.ask(BREAKDOWN)
        first, *rest = self.list()
        left = json.loads(self.delete(first["id"]).body)["answers"]
        self.assertEqual(left, rest)
        self.assertEqual(self.visitor.get(f"/history/{first['id']}").status, 404)
        self.assertEqual(json.loads(self.delete("all").body)["answers"], [])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_other_sites_sessions_and_paths_are_refused(self):
        self.visitor.ask(BREAKDOWN)
        (about,) = self.list()
        for changes in ({"Origin": "https://example.com"}, {"X_DataPilot_Token": "x"}, {"Cookie": None}):
            self.assertEqual(self.delete("all", **changes).status, 403)
        for path in ("/history", f"/history/{about['id']}", f"/history/{about['id']}/trace.json"):
            self.assertEqual(self.visitor.get(path, Cookie=None).status, 403)
            self.assertEqual(self.visitor.get(path, Sec_Fetch_Site="cross-site").status, 403)
        for path in (f"/history/{about['id']}/about.json", "/history/..", f"/history/{about['id']}/../x", "/history/"):
            self.assertEqual(self.visitor.get(path).status, 404)
        for what in ("..", "", None, 1, "x", ["all"]):
            self.assertEqual(self.delete(what).status, 400)
        self.assertEqual(len(self.list()), 1)

    def test_a_full_disk_or_a_damaged_answer_does_not_stop_the_page(self):
        with mock.patch.object(history.History, "add", side_effect=OSError), mock.patch("sys.stderr"):
            self.assertEqual(self.visitor.ask(BREAKDOWN)[1]["outcome"], "answered")
        self.visitor.ask(BREAKDOWN)
        (about,) = self.list()
        (self.folder / about["id"] / "about.json").write_text("{")
        self.assertEqual((self.list(), self.visitor.get(f"/history/{about['id']}").status), ([], 404))

    def test_the_oldest_are_deleted_first(self):
        with mock.patch.object(history, "MAX_ANSWERS", 2):
            for quarter in ("Q1", "Q2", "Q3"):
                with mock.patch.object(history, "datetime") as now:
                    now.now.return_value = datetime(2026, 1, int(quarter[1]))
                    self.visitor.ask(f"Show gross sales by region for {quarter} 2025.")
        self.assertEqual([about["question"][-8:-1] for about in self.list()], ["Q3 2025", "Q2 2025"])


class CsvTests(unittest.TestCase):
    def read(self, record):
        return list(csv.reader(io.StringIO(csv_bytes(record).decode("utf-8-sig"))))

    def test_amounts_and_percentages_are_plain_numbers(self):
        record = QueryRecord("Q1", "", {}, "ok", ("region", "group_sales_cents", "total_sales_cents", "share_bps"),
                             (("Nørd", 123456, 400000, 3086),), meaning=ShareMeaning("region"), currency="GBP")
        self.assertEqual(self.read(record), [["region", "group_sales (GBP)", "total_sales (GBP)", "share (%)"],
                                             ["Nørd", "1234.56", "4000", "30.86"]])

    def test_a_name_cannot_become_a_formula(self):
        names = ("=1+1", "+1", "-1", "@x", " =1", "\t=1", "plain, \"quoted\"")
        record = QueryRecord("Q1", "", {}, "ok", ("name", "n"), tuple((name, -5) for name in names))
        rows = self.read(record)[1:]
        self.assertEqual([row[0] for row in rows], [f"'{name}" for name in names[:-1]] + [names[-1]])
        self.assertEqual({row[1] for row in rows}, {"-5"})  # a real number stays one


if __name__ == "__main__":
    unittest.main()
