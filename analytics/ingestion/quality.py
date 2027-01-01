"""Checks that must pass before anything is loaded, and the summary of what was found."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pandas as pd

from analytics.ingestion.classify import FLAGS, STATUSES, overlap_period

# What the published file must contain. Other files, such as the test workbook, have no entry.
KNOWN_SOURCES = {
    "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb": {1: 525_461, 2: 541_910},
}
ATTRIBUTION = {
    "title": "Online Retail II",
    "author": "Daqing Chen, UCI Machine Learning Repository",
    "doi": "https://doi.org/10.24432/C5CG6D",
    "licence": "CC BY 4.0",
    "currency": "GBP",
}


def pounds(milli: int) -> str:
    return str(Decimal(int(milli)).scaleb(-3))


def check(lines: pd.DataFrame, sha256: str) -> list[dict[str, Any]]:
    """Every check with the number of lines or invoices that break it."""
    kept = lines[lines["status"] != "overlap_copy"]
    per_invoice = kept.groupby("invoice").agg(
        customers=("customer_id", lambda ids: ids.nunique(dropna=False)),
        countries=("country", "nunique"), sheets=("sheet_id", "nunique"),
        first=("invoiced_at", "min"), last=("invoiced_at", "max"))
    sheet_rows = lines.groupby("sheet_id").size().to_dict()
    expected = KNOWN_SOURCES.get(sha256, sheet_rows)
    second_first = lines.loc[lines["sheet_id"] == 2, "invoiced_at"].min()
    cancelled = lines["status"] == "cancellation"
    broken = {
        "The sheets have the expected number of rows": int(sheet_rows != expected),
        "Each sheet and row number occurs once": lines.duplicated(["sheet_id", "source_row"]).sum(),
        "No row number is skipped": sum(
            rows["source_row"].max() - 1 != len(rows) for _, rows in lines.groupby("sheet_id")),
        "Every line has a known status": (~lines["status"].isin(STATUSES) | (lines["status"] == "unclassified")).sum(),
        "Every line in the repeated days has an equal partner": (
            overlap_period(lines) & lines["copy_of_row"].isna()).sum(),
        "No partner is used twice": lines["copy_of_row"].dropna().duplicated().sum(),
        "The second sheet starts after the remaining first one ends": int(
            kept.loc[kept["sheet_id"] == 1, "invoiced_at"].max() >= second_first),
        "Invoice numbers have six digits, with A or C at most": (
            ~lines["invoice"].str.fullmatch(r"[AC]?\d{6}")).sum(),
        "Customer IDs have five digits or are missing": (
            ~lines["customer_id"].str.fullmatch(r"\d{5}").fillna(True).astype(bool)).sum(),
        "Each invoice has one customer and one country": (
            (per_invoice["customers"] > 1) | (per_invoice["countries"] > 1)).sum(),
        "No invoice is in both sheets": (per_invoice["sheets"] > 1).sum(),
        "All lines of an invoice are within an hour": (
            per_invoice["last"] - per_invoice["first"] > pd.Timedelta(hours=1)).sum(),
        "Sales have a positive quantity and price": (
            (lines["status"] == "sale") & ((lines["quantity"] <= 0) | (lines["price_milli"] <= 0))).sum(),
        "Cancellations have a positive price": (cancelled & (lines["price_milli"] <= 0)).sum(),
        "Negative prices occur only in accounting adjustments": (
            (lines["price_milli"] < 0) & ~lines["invoice"].str.startswith("A")).sum(),
    }
    return [{"check": name, "broken": int(count), "passed": not count} for name, count in broken.items()]


def summarize(lines: pd.DataFrame, sha256: str, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts and totals only: no customer ID leaves the database."""
    def size(rows: pd.DataFrame) -> dict[str, Any]:
        return {"lines": len(rows), "value": pounds(rows["value_milli"].sum())}

    kept = lines[lines["status"] != "overlap_copy"]
    sales = lines[lines["status"] == "sale"]
    last = kept["invoiced_at"].max()
    return {
        "source": {**ATTRIBUTION, "sha256": sha256,
                   "rows_per_sheet": {str(k): int(v) for k, v in lines.groupby("sheet_id").size().items()}},
        "period": {"first": str(kept["invoiced_at"].min()), "last": str(last),
                   "last_month_complete": bool((last + pd.Timedelta(days=1)).month != last.month)},
        "raw": size(lines),
        "after_removing_overlap": size(kept),
        "status": {name: {**size(lines[lines["status"] == name]), "meaning": meaning}
                   for name, meaning in STATUSES.items()},
        "status_by_item_type": {
            f"{status} / {kind}": size(rows) for (status, kind), rows in kept.groupby(["status", "item_type"])},
        "flags_after_removing_overlap": {
            name: {**size(kept[kept[name]]), "meaning": meaning} for name, meaning in FLAGS.items()},
        "sales_without_customer": size(sales[sales["missing_customer"]]),
        "distinct_after_removing_overlap": {
            "invoices": int(kept["invoice"].nunique()), "sales_invoices": int(sales["invoice"].nunique()),
            "stock_codes_as_written": int(kept["stock_code"].nunique()),
            "stock_codes_tidied": int(kept["stock_code"].str.strip().str.upper().nunique()),
            "customers": int(kept["customer_id"].nunique()), "countries": int(kept["country"].nunique())},
        "checks": checks,
    }


def as_markdown(summary: dict[str, Any]) -> str:
    source, raw, kept = summary["source"], summary["raw"], summary["after_removing_overlap"]

    def table(head: str, rows: dict[str, Any]) -> list[str]:
        explained = all("meaning" in row for row in rows.values())
        return ["", f"| {head} | Lines | Value (£) |" + " Meaning |" * explained, "|---|---:|---:|" + "---|" * explained, *(
            f"| {name} | {row['lines']:,} | {Decimal(row['value']):,.2f} |"
            + (f" {row['meaning']} |" if explained else "") for name, row in rows.items())]

    return "\n".join([
        "# Data quality summary",
        "Written by `python -m analytics.ingestion`. Do not edit by hand.", "",
        f"Source: {source['title']} by {source['author']}, {source['doi']}, {source['licence']}.  ",
        f"SHA-256: `{source['sha256']}`  ",
        f"Period: {summary['period']['first']} to {summary['period']['last']}"
        + ("" if summary["period"]["last_month_complete"] else ". The last month is not complete"), "",
        "“Value” is quantity × price, with its sign. It is not revenue.", "",
        "## Where every line went",
        f"All {raw['lines']:,} lines of the workbook have exactly one status. {kept['lines']:,} remain "
        "after removing the days that both sheets contain.",
        *table("Status", summary["status"]),
        f"| **Total** | **{raw['lines']:,}** | **{Decimal(raw['value']):,.2f}** | |", "",
        "## Products and charges", "Without the repeated days. `analytics/stock_codes.csv` lists the charges.",
        *table("Status / type", summary["status_by_item_type"]), "",
        "## Flags", "A line can have several. Without the repeated days.",
        *table("Flag", summary["flags_after_removing_overlap"]), "",
        "## Checks", "", "| Check | Broken | Result |", "|---|---:|---|",
        *(f"| {item['check']} | {item['broken']:,} | {'passed' if item['passed'] else 'FAILED'} |"
          for item in summary["checks"]), ""])
