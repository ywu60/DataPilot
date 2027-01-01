"""Importing a CSV file: what is read, what is left out, and that nothing is silent."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stand_in import without_model  # noqa: E402
from test_local import INSTALLED, Scripted, measure, steps  # noqa: E402
from datapilot.__main__ import main  # noqa: E402
from datapilot.agent import analyze  # noqa: E402
from datapilot.data import demo  # noqa: E402
from datapilot.datasets import DATASETS, load_context  # noqa: E402
from datapilot.gateway import PolicyViolation, QueryGateway  # noqa: E402
from datapilot.importing import ImportProblem, available, import_csv  # noqa: E402
from datapilot.local_planner import LocalPlanner  # noqa: E402
from datapilot.offline import OfflinePlanner, relevant  # noqa: E402
from datapilot.report import render_html, render_text  # noqa: E402

HEAD = "Invoice,Date,Description,Quantity,Price,Customer ID,Country\n"


class ImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.dict(os.environ, {"DATAPILOT_HOME": str(self.folder / "home")})
        patch.start()
        self.addCleanup(patch.stop)

    def file(self, text, encoding="utf-8"):
        path = self.folder / "sales.csv"
        path.write_bytes(text.encode(encoding))
        return path

    def load(self, text, name="shop", **options):
        return import_csv(self.file(text), name, **options)

    def rows(self, sql, name="shop"):
        conn = available()[name].connect()
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def ask(self, question, name="shop"):
        return analyze(question, available()[name], OfflinePlanner())

    def test_the_demo_data_gives_the_same_answers_after_an_import(self):
        data = demo.generate_rows()
        people = {row[0]: row for row in data["customers"]}
        goods = {row[0]: row for row in data["products"]}
        orders = {row[0]: row for row in data["orders"]}
        lines = ["Order ID;Order Date;Product;Category;Qty;Unit Price;Customer;Region"]
        for order, _, product, quantity, cents in data["order_items"]:
            _, customer, day = orders[order]
            lines.append(f"{order};{day};{goods[product][1]};{goods[product][2]};{quantity};{cents / 100:.2f};"
                         f"{people[customer][1]};{people[customer][2]}")
        done = self.load("\n".join(lines))
        self.assertEqual((done.kept, done.lines, done.dataset.notes), (len(lines) - 1, len(lines) - 1, ()))
        for question in ("Show gross sales by region for Q3 2025.", "number of customers in 2025",
                         "Why did gross sales fall in Q4 2025 compared with Q3 2025?", "average order value in 2024",
                         "top 3 products by units in 2025", "Share of orders by region in 2025"):
            with self.subTest(question):
                own = analyze(question, DATASETS["retail-demo"], OfflinePlanner())
                self.assertEqual([q.rows for q in self.ask(question).queries], [q.rows for q in own.queries])

    def test_lines_that_are_not_sales_are_counted_and_shown(self):
        done = self.load(HEAD + (
            "1,2025-01-05,Lamp,2,10.00,7,Spain\n"
            "C2,2025-01-06,Lamp,-2,10.00,7,Spain\n"  # a return
            "3,2025-01-07,,1,10.00,7,Spain\n"  # no product
            "4,2025-02-30,Lamp,1,10.00,7,Spain\n"  # no such day
            "5,2025-01-08,Lamp,1.5,10.00,7,Spain\n"
            "6,2025-01-09,Lamp,1,\"12,50\",7,Spain\n"  # a decimal comma
            "7,2025-01-10,Lamp,1\n"  # too short
            "\n"
            "8,2025-01-11,Vase,1,\"1,234.505\",,Spain\n"))
        self.assertEqual((done.lines, done.kept), (8, 2))
        notes = " ".join(done.dataset.notes)
        for part in ("6 of 8 lines", "1 returns", "2 lines without", "3 lines with a date or number", "no category",
                     "1 unit prices were rounded", "no customer"):
            self.assertIn(part, notes)
        self.assertEqual(self.rows("SELECT SUM(quantity * unit_price_cents) FROM order_items"), [(2000 + 123451,)])
        run = self.ask("Show gross sales by region")
        for shown in (render_text(run), render_html(run)):
            self.assertIn("6 of 8 lines", shown)
            self.assertIn("Imported", render_html(run))

    def test_customers_are_counted_once_and_sales_keep_their_region(self):
        self.load(HEAD + "1,2025-01-05,Lamp,1,10,7,Spain\n2,2025-01-06,Lamp,1,20,7,France\n"
                         "3,2025-01-06,Lamp,1,40,,France\n4,2025-01-07,Lamp,1,80,,Spain\n")
        self.assertEqual(self.ask("number of customers in 2025").queries[0].rows, ((1,),))
        self.assertEqual(dict(self.ask("Show gross sales by region for 2025").queries[1].rows), {"Spain": 9000, "France": 6000})

    def test_currency(self):
        self.load(HEAD + "1,2025-01-05,Lamp,1,£10,7,Spain\n", currency="GBP")
        run = self.ask("gross sales in 2025")
        self.assertIn("£10.00", run.claims[0].text)
        self.assertEqual(run.claims[0].evidence[0].unit, "GBP cents")
        self.assertNotIn("$", render_text(run))

    def test_the_order_of_dates_is_never_guessed(self):
        line = "1,{},Lamp,1,10,7,Spain\n"
        unclear = HEAD + line.format("05/03/2025")
        with self.assertRaisesRegex(ImportProblem, "--dates"):
            self.load(unclear)
        for order, expected in (("dmy", "2025-03-05"), ("mdy", "2025-05-03")):
            self.load(unclear, name=order, dates=order)
            self.assertEqual(self.rows("SELECT order_date FROM orders", order), [(expected,)])
        self.load(unclear + line.format("25/03/2025 08:15"), name="settled")
        self.assertEqual(self.rows("SELECT MIN(order_date) FROM orders", "settled"), [("2025-03-05",)])
        with self.assertRaisesRegex(ImportProblem, "same order"):
            self.load(unclear + line.format("25/03/2025") + line.format("03/25/2025"), name="mixed")

    def test_columns_can_be_chosen(self):
        text = "a,b,c,d,e\n1,2025-01-05,Lamp,1,10\n"
        with self.assertRaisesRegex(ImportProblem, "The file has: a, b, c, d, e"):
            self.load(text)
        chosen = {"order": "a", "date": "b", "product": "c", "quantity": "d", "price": "e"}
        self.assertEqual(self.load(text, columns=chosen).kept, 1)
        for wrong in ({**chosen, "price": "d"}, {**chosen, "price": "f"}, {**chosen, "colour": "a"}):
            with self.assertRaises(ImportProblem):
                self.load(text, name="wrong", columns=wrong)
        self.assertNotIn("wrong", available())

    def test_a_failed_import_keeps_the_dataset(self):
        good = HEAD + "1,2025-01-05,Lamp,1,10,7,Spain\n"
        self.load(good)
        with self.assertRaisesRegex(ImportProblem, "already"):
            self.load(good)
        with self.assertRaisesRegex(ImportProblem, "no line"):
            self.load(HEAD + "1,x,Lamp,1,10,7,Spain\n", replace=True, dates="ymd")
        self.assertEqual(self.ask("gross sales in 2025").queries[0].rows, ((1000,),))
        self.assertEqual([path.name for path in (self.folder / "home" / "datasets").iterdir()], ["shop.sqlite"])

    def test_names_cannot_leave_the_folder_or_hide_a_dataset(self):
        for name in ("../x", "a/b", "", "Shop", "retail-demo", "-x", "x" * 41, "a.b"):
            with self.subTest(name), self.assertRaises(ImportProblem):
                self.load(HEAD + "1,2025-01-05,Lamp,1,10,7,Spain\n", name=name)

    def test_hostile_text_stays_text(self):
        product = "'); DROP TABLE orders; --<script>alert(1)</script>"
        self.load(HEAD + f'1,2025-01-05,"{product}",1,10,7,Spain\n')
        run = self.ask("top 3 products by units in 2025")
        self.assertEqual(run.queries[0].rows, ((product, 1),))
        self.assertNotIn("<script>", render_html(run))

    def test_queries_cannot_write_or_read_the_import_notes(self):
        self.load(HEAD + "1,2025-01-05,Lamp,1,10,7,Spain\n")
        conn = available()["shop"].connect()
        self.addCleanup(conn.close)
        gateway = QueryGateway(conn)
        for sql in ("SELECT info FROM import_info", "SELECT COUNT(*) FROM import_info", "DELETE FROM orders"):
            with self.subTest(sql), self.assertRaises(PolicyViolation):
                gateway.execute(sql)

    def test_a_model_gets_only_the_names_of_the_question(self):
        text = HEAD + "".join(f"{i},2025-01-05,Thing number {i:04d},1,10,7,Spain\n" for i in range(3000))
        self.load(text)
        data = available()["shop"]
        conn = data.connect()
        self.addCleanup(conn.close)
        context = relevant(load_context(data, conn), ["sales of thing number 0042 please"])
        self.assertEqual(context.dimension_values["product"], ("Thing number 0042",))
        self.assertEqual((context.dimension_values["region"], context.left_out), (("Spain",), {"product": 3000}))
        run = self.ask("Show gross sales by product for 2025")  # all 3,000 are read and added up
        self.assertEqual((run.outcome, len(run.queries[1].rows)), ("answered", 3000))
        self.assertIn("first 200 of 3,000 rows", render_html(run))

    def test_the_files_word_for_a_region_is_understood(self):
        text = HEAD + "1,2025-01-05,Lamp,1,10,7,Spain\n2,2025-01-06,Lamp,1,30,8,France\n"
        plan = steps(measure(period="2025", group_by=["region"], rank="highest", top=1))
        for header, question, outcome in (("Country", "Which country had the highest gross sales in 2025?", "answered"),
                                          ("Country", "top 1 countries by gross sales in 2025", "answered"),
                                          ("Region", "Which country had the highest gross sales in 2025?", "clarify")):
            with self.subTest(question, header=header):
                self.load(text.replace("Country", header), replace=True)
                model = Scripted(plan)
                run = analyze(question, available()["shop"], LocalPlanner(model, INSTALLED))
                self.assertEqual((run.outcome, run.question), (outcome, question), run.planner_message)
                self.assertEqual("called region here" in " ".join(run.interpretation), outcome == "answered")

    def test_command_line(self):
        path = self.file(HEAD + "1,2025-01-05,Lamp,1,10,7,Spain\n")
        out, err = io.StringIO(), io.StringIO()
        with without_model(), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["import", str(path), "--name", "shop", "--currency", "EUR"]), 0)
            self.assertEqual(main(["datasets"]), 0)
            self.assertEqual(main(["ask", "gross sales in 2025", "--dataset", "shop"]), 0)
            self.assertEqual(main(["import", str(path), "--name", "shop"]), 2)
            self.assertEqual(main(["import", str(self.folder / "missing.csv"), "--name", "other"]), 2)
        for part in ("Imported 1 of 1 lines", "product = Description", "shop  2025-01-05", "€10.00"):
            self.assertIn(part, out.getvalue())
        self.assertIn("already", err.getvalue())


if __name__ == "__main__":
    unittest.main()
