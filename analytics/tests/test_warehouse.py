"""Build the warehouse from the small workbook and compare it with results worked out by hand."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

import openpyxl
import psycopg
import pytest

from analytics import build_workbook, export_bi, run_sql, warehouse
from analytics.ingestion import load as loading
from analytics.ingestion.classify import classify
from analytics.ingestion.source import read_workbook
from analytics.tests.conftest import temporary_database
from analytics.tests.small_data import workbook

SOURCE = {"sha256": "x", "title": "x", "doi": "x", "licence": "x"}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("warehouse")
    with temporary_database("dbt") as conn:
        loading.load(conn, classify(read_workbook(workbook(folder / "x.xlsx"))), SOURCE)
        conn.commit()
        logs = {"DBT_LOG_PATH": str(folder), "DBT_TARGET_PATH": str(folder / "target")}
        assert warehouse.dbt("build", "--quiet", **logs).returncode == 0  # also runs all dbt tests
        assert warehouse.dbt("run", "--quiet", **logs).returncode == 0  # a second build works too
        yield conn


def rows(conn, query):
    return conn.execute(query).fetchall()


def test_months(built):
    found = rows(built, """SELECT month_start, is_complete_month, gross_sales, returns, sales_invoices, active_customers
                           FROM mart.mart_sales_monthly WHERE gross_sales > 0 ORDER BY 1""")
    assert found == [
        (date(2010, 11, 1), False, Decimal("51.000"), Decimal("-10.200"), 1, 1),  # without postage of 18.00
        (date(2010, 12, 1), True, Decimal("9.100"), 0, 2, 1),  # repeated days counted once; one customer unknown
        (date(2011, 12, 1), False, Decimal("168469.600"), Decimal("-168469.600"), 1, 1)]
    assert rows(built, "SELECT count(*) FROM mart.mart_sales_monthly") == [(14,)]  # also months without sales


def test_products(built):
    found = rows(built, """SELECT stock_code, gross_units, net_units, return_value_rate, rank_gross_units, rank_net_units
                           FROM mart.mart_product_performance ORDER BY 1""")
    assert [row[:3] for row in found] == [("22086", 2, 2), ("23843", 80995, 0), ("85123A", 22, 18)]
    assert found[1][3:] == (1, 1, 3)  # the best seller by gross units is the last one by net units


def test_customers(built):
    assert rows(built, "SELECT customer_id, frequency, net_sales FROM mart.mart_customer_rfm ORDER BY 1") == [
        ("13085", 1, Decimal("40.800")), ("16446", 1, 0), ("17850", 1, Decimal("5.100"))]
    assert rows(built, "SELECT is_known, country_count FROM mart.dim_customer WHERE customer_id = 'unknown'") == [(False, None)]


def test_cohorts_end_with_the_data(built):
    found = rows(built, """SELECT cohort_month, max(months_since_first), sum(active_customers)
                           FROM mart.mart_customer_cohort GROUP BY 1 ORDER BY 1""")
    assert found == [(date(2010, 11, 1), 13, 1), (date(2010, 12, 1), 12, 1), (date(2011, 12, 1), 0, 1)]


def test_reader_sees_only_finished_tables_and_cannot_write(built):
    def refused(statement):
        with loading.connect(reader=True) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SET TRANSACTION READ WRITE")  # so that the missing rights are tested, not the setting
            conn.execute(statement)

    with loading.connect(reader=True) as conn:
        assert conn.execute("SELECT count(*) FROM mart.fct_transaction_line").fetchone() == (13,)
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("CREATE TEMP TABLE t (x int)")
    for statement in ("DELETE FROM mart.fct_transaction_line", "UPDATE mart.dim_country SET country = 'x'",
                      "INSERT INTO mart.dim_country VALUES ('x', false, false)", "DROP TABLE mart.dim_country",
                      "CREATE TABLE mart.t (x int)", "CREATE TABLE public.t (x int)",
                      "SELECT * FROM raw.invoice_line", "SELECT * FROM staging.stg_invoice_line"):
        refused(statement)


def test_every_analysis_runs(built, tmp_path):
    assert run_sql.main(["--output", str(tmp_path)]) == 0
    assert len(list(tmp_path.glob("*.csv"))) == len(list(run_sql.QUERIES.glob("*.sql"))) >= 12
    weeks = [date.fromisoformat(line.split(",")[0])
             for line in (tmp_path / "02_weekly_trend.csv").read_text().splitlines()[1:]]
    # Whole weeks only, and none is missing, also those without sales.
    assert weeks == [date(2010, 12, 6) + timedelta(weeks=number) for number in range(52)]


def test_exports_and_workbook(built, tmp_path):
    assert export_bi.main(["--output", str(tmp_path)]) == 0
    for path in tmp_path.glob("*.csv"):
        text = path.read_text(encoding="utf-8")
        assert not any(number in text for number in ("13085", "17850", "16446")), path.name  # no customer IDs
    target = tmp_path / "report.xlsx"
    assert build_workbook.main(["--input", str(tmp_path), "--output", str(target)]) == 0
    book = openpyxl.load_workbook(target)
    assert book["Data sales"].tables["Sales"].ref == "A1:J5"  # 4 days and countries with sales or returns
    names = {table: [cell.value for cell in sheet[1]] for sheet in book for table in sheet.tables}
    formulas = [cell.value for sheet in book for row in sheet.iter_rows() for cell in row
                if isinstance(cell.value, str) and cell.value.startswith("=")]
    for table, column in re.findall(r"(\w+)\[(\w+)\]", " ".join(formulas)):
        assert column in names[table]  # a wrong name would only show as an error in Excel
    found = [[cell.value for cell in row] for row in book["Data products"].iter_rows(min_row=2)]
    assert [(row[0], row[5], row[6], row[7]) for row in found] == [("23843", 80995, 0, 1), ("85123A", 22, 18, 2), ("22086", 2, 2, 3)]
