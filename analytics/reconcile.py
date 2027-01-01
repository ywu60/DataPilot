"""Recalculate the key figures without the warehouse and compare them with it.

Usage: python -m analytics.reconcile [--output FOLDER]

The figures come from the older CSV file, which scripts/get_online_retail.py writes with its own
reader. The rules are written again in pandas, so a mistake in the SQL would show up here.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd
import psycopg

from analytics.ingestion.load import LoadError, connect

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / ".cache/online-retail/online_retail_ii.csv"


def read(path: Path) -> pd.DataFrame:
    """Merchandise sales and returns, with money in whole thousandths of a pound."""
    lines = pd.read_csv(path, dtype=str, keep_default_na=False)
    lines.columns = ["invoice", "code", "description", "quantity", "at", "price", "customer", "country"]
    with (ROOT / "analytics/stock_codes.csv").open(encoding="utf-8", newline="") as file:
        not_products = {row["stock_code"] for row in csv.DictReader(file)}
    lines["code"] = lines["code"].str.strip().str.upper()
    lines = lines[~lines["code"].isin(not_products)].copy()
    lines["quantity"] = lines["quantity"].astype(int)
    lines["value"] = lines["quantity"] * (lines["price"].astype(float) * 1000).round().astype("int64")
    lines["at"] = pd.to_datetime(lines["at"])
    lines["month"] = lines["at"].dt.to_period("M")
    lines["cancelled"] = lines["invoice"].str.startswith("C")
    return lines


def calculate(lines: pd.DataFrame) -> dict[str, dict]:
    """Each figure as {key: value}, in the same form as the queries below."""
    sales, returns = lines[~lines["cancelled"]], lines[lines["cancelled"]]
    known = sales[sales["customer"] != ""]
    first = known.groupby("customer")["month"].min()
    cohorts = known.drop_duplicates(["customer", "month"]).assign(cohort=lambda rows: rows["customer"].map(first))
    everyone = lines[lines["customer"].isin(known["customer"])]
    return {
        "gross sales by month": sales.groupby("month")["value"].sum(),
        "returns by month": returns.groupby("month")["value"].sum(),
        "sales invoices by month": sales.groupby("month")["invoice"].nunique(),
        "active customers by month": known.groupby("month")["customer"].nunique(),
        "gross sales by country": sales.groupby("country")["value"].sum(),
        "sales invoices by country": sales.groupby("country")["invoice"].nunique(),
        "net units by product": lines.groupby("code")["quantity"].sum(),
        "net sales by product": lines.groupby("code")["value"].sum(),
        "net sales by customer": everyone.groupby("customer")["value"].sum(),
        "invoices by customer": known.groupby("customer")["invoice"].nunique(),
        "last purchase by customer": known.groupby("customer")["at"].max().dt.strftime("%Y-%m-%d"),
        "cohort activity": cohorts.groupby([cohorts["cohort"].astype(str) + " > " + cohorts["month"].astype(str)]).size(),
    }


QUERIES = {
    "gross sales by month": "SELECT to_char(month_start, 'YYYY-MM'), gross_sales * 1000 FROM mart.mart_sales_monthly",
    "returns by month": "SELECT to_char(month_start, 'YYYY-MM'), returns * 1000 FROM mart.mart_sales_monthly",
    "sales invoices by month": "SELECT to_char(month_start, 'YYYY-MM'), sales_invoices FROM mart.mart_sales_monthly",
    "active customers by month": "SELECT to_char(month_start, 'YYYY-MM'), active_customers FROM mart.mart_sales_monthly",
    "gross sales by country": "SELECT country, gross_sales * 1000 FROM mart.mart_country_performance",
    "sales invoices by country": "SELECT country, sales_invoices FROM mart.mart_country_performance",
    "net units by product": "SELECT stock_code, net_units FROM mart.mart_product_performance",
    "net sales by product": "SELECT stock_code, net_sales * 1000 FROM mart.mart_product_performance",
    "net sales by customer": "SELECT customer_id, net_sales * 1000 FROM mart.mart_customer_rfm",
    "invoices by customer": "SELECT customer_id, frequency FROM mart.mart_customer_rfm",
    "last purchase by customer": "SELECT customer_id, last_purchase_date::text FROM mart.mart_customer_rfm",
    "cohort activity": """SELECT to_char(cohort_month, 'YYYY-MM') || ' > ' || to_char(activity_month, 'YYYY-MM'), active_customers
                          FROM mart.mart_customer_cohort WHERE active_customers > 0""",
}


def compare(conn: psycopg.Connection, expected: dict[str, dict]) -> list[dict]:
    """The number of equal and different values. Keys that only one side has count as different."""
    results = []
    for name, query in QUERIES.items():
        stored = {key: int(value) if isinstance(value, Decimal) else value for key, value in conn.execute(query)}
        separate = {str(key): value if isinstance(value, str) else int(value) for key, value in expected[name].items()}
        different = [key for key in stored.keys() | separate.keys() if stored.get(key) != separate.get(key)]
        results.append({"figure": name, "compared": len(stored.keys() | separate.keys()), "different": len(different)})
    return results


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.reconcile", description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/reconciliation")
    output = parser.parse_args(arguments).output
    if not CSV.is_file():
        print(f"{CSV} is missing. scripts/get_online_retail.py writes it.", file=sys.stderr)
        return 2
    try:
        with connect(reader=True) as conn:
            results = compare(conn, calculate(read(CSV)))
    except (LoadError, psycopg.Error) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for row in results:
        print(f"{row['figure']}: {row['compared']:,} compared, {row['different']:,} different")
    return int(any(row["different"] for row in results))


if __name__ == "__main__":
    sys.exit(main())
