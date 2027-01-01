"""Write small tables for Tableau and Excel, without customer IDs, and the figures to compare with.

Usage: python -m analytics.export_bi [--output FOLDER]
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import psycopg

from analytics.ingestion.load import LoadError, connect

ROOT = Path(__file__).resolve().parents[1]

TABLES = {
    # One row for each day and country. All figures can be added up.
    "sales_daily": """
        SELECT s.date_day AS date, s.country, round(s.gross_sales, 2) AS gross_sales, round(s.returns, 2) AS returns,
            round(s.net_sales, 2) AS net_sales, s.sales_invoices, s.gross_units, s.returned_units,
            CASE WHEN d.is_complete_month THEN 'Yes' ELSE 'No' END AS complete_month,
            CASE WHEN s.date_day < '2010-12-01' THEN 'Dec 2009 - Nov 2010' WHEN s.date_day < '2011-12-01'
                THEN 'Dec 2010 - Nov 2011' ELSE 'Dec 2011 (9 days)' END AS period
        FROM mart.mart_sales_daily s JOIN mart.dim_date d USING (date_day) ORDER BY 1, 2""",
    # Active customers must not be added up over months, so they have their own table.
    "customers_monthly": """
        SELECT month_start AS month, active_customers, round(gross_sales_unknown_customer, 2) AS gross_sales_without_customer_id,
            round(gross_sales, 2) AS gross_sales, CASE WHEN is_complete_month THEN 'Yes' ELSE 'No' END AS complete_month
        FROM mart.mart_sales_monthly ORDER BY 1""",
    "products_monthly": """
        SELECT date_trunc('month', f.invoice_date)::date AS month, f.stock_code, p.description,
            round(coalesce(sum(f.line_value) FILTER (WHERE f.is_gross_sale), 0), 2) AS gross_sales,
            round(coalesce(sum(f.line_value) FILTER (WHERE f.is_return), 0), 2) AS returns,
            round(sum(f.line_value), 2) AS net_sales,
            coalesce(sum(f.quantity) FILTER (WHERE f.is_gross_sale), 0) AS gross_units, sum(f.quantity) AS net_units
        FROM mart.fct_transaction_line f JOIN mart.dim_product p USING (stock_code)
        WHERE f.is_gross_sale OR f.is_return GROUP BY 1, 2, 3 ORDER BY 1, 2""",
    # Groups of customers with equal scores instead of single customers.
    "customer_groups": """
        SELECT segment, recency_score, frequency_score, monetary_score, count(*) AS customers,
            round(sum(net_sales), 2) AS net_sales, sum(frequency) AS sales_invoices,
            count(*) FILTER (WHERE frequency >= 2) AS repeat_customers
        FROM mart.mart_customer_rfm GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4""",
    # Months that the data does not cover completely have no row, so their cells stay empty.
    "cohorts": """
        SELECT cohort_month, months_since_first, cohort_size, active_customers, round(retention_rate, 4) AS retention_rate
        FROM mart.mart_customer_cohort WHERE is_complete_month ORDER BY 1, 2""",
    "line_status": """
        SELECT used_for, status, item_type, lines, round(line_value, 2) AS line_value
        FROM mart.mart_line_reconciliation ORDER BY 1, 2, 3""",
}

_LINES = "FROM mart.fct_transaction_line WHERE"
# From single lines and not from the exported tables, so that they are a real comparison.
REFERENCE = {
    "Gross sales, whole period": f"SELECT round(sum(line_value), 2) {_LINES} is_gross_sale",
    "Returns, whole period": f"SELECT round(sum(line_value), 2) {_LINES} is_return",
    "Net sales, whole period": f"SELECT round(sum(line_value), 2) {_LINES} is_gross_sale OR is_return",
    "Sales invoices, whole period": f"SELECT count(DISTINCT invoice) {_LINES} is_gross_sale",
    "Net sales, Dec 2009 - Nov 2010": f"SELECT round(sum(line_value), 2) {_LINES} (is_gross_sale OR is_return) AND invoice_date < '2010-12-01'",
    "Net sales, Dec 2010 - Nov 2011": f"SELECT round(sum(line_value), 2) {_LINES} (is_gross_sale OR is_return) AND invoice_date BETWEEN '2010-12-01' AND '2011-11-30'",
    "Gross sales, November 2011": f"SELECT round(sum(line_value), 2) {_LINES} is_gross_sale AND date_trunc('month', invoice_date) = '2011-11-01'",
    "Active customers, November 2011": f"SELECT count(DISTINCT customer_id) {_LINES} is_gross_sale AND customer_id <> 'unknown' AND date_trunc('month', invoice_date) = '2011-11-01'",
    "Net sales, Germany": f"SELECT round(sum(line_value), 2) {_LINES} (is_gross_sale OR is_return) AND country = 'Germany'",
    "Sales invoices, France": f"SELECT count(DISTINCT invoice) {_LINES} is_gross_sale AND country = 'France'",
    "Net units, product 23843": f"SELECT sum(quantity) {_LINES} (is_gross_sale OR is_return) AND stock_code = '23843'",
    "Net sales, product 85123A": f"SELECT round(sum(line_value), 2) {_LINES} (is_gross_sale OR is_return) AND stock_code = '85123A'",
    "Known customers with a purchase": f"SELECT count(DISTINCT customer_id) {_LINES} is_gross_sale AND customer_id <> 'unknown'",
    "Customers with two or more orders": f"SELECT count(*) FROM (SELECT customer_id {_LINES} is_gross_sale AND customer_id <> 'unknown' GROUP BY 1 HAVING count(DISTINCT invoice) >= 2) c",
}


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.export_bi", description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/bi")
    output = parser.parse_args(arguments).output
    output.mkdir(parents=True, exist_ok=True)
    try:
        with connect(reader=True) as conn:
            tables = {name: conn.execute(query) for name, query in TABLES.items()}
            for name, cursor in tables.items():
                rows = cursor.fetchall()
                _write(output / f"{name}.csv", [column.name for column in cursor.description], rows)
                print(f"{name}: {len(rows):,} rows")
            figures = []
            for name, query in REFERENCE.items():
                found = conn.execute(query).fetchone()[0]
                figures.append((name, 0 if found is None else found, query))  # a sum over no lines is empty
            _write(output / "reference.csv", ["figure", "value", "query"], figures)
    except (LoadError, psycopg.Error) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


def _write(path: Path, names: list[str], rows: list[tuple]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        csv.writer(file, lineterminator="\n").writerows([names, *rows])


if __name__ == "__main__":
    sys.exit(main())
