"""Check documented results against saved artifacts and validate local links."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGES = ("README.md", *(p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "docs").glob("*.md"))))


def load(name):
    return json.loads((ROOT / "artifacts" / name).read_text(encoding="utf-8"))


def read(page):
    return (ROOT / page).read_text(encoding="utf-8")


def contains(page, *claims):
    # Line wrapping and Markdown emphasis should not affect figure checks.
    normalized = " ".join(page.replace("**", "").split())
    for claim in claims:
        assert claim in normalized, claim


def test_figures():
    readme = read("README.md")
    case_study = read("docs/CASE_STUDY.md")
    final = read("docs/FINAL_RESULTS.md")
    figures = load("analysis/figures.json")
    quality = load("data-quality/summary.json")
    ai = load("ai-benchmark/agent.json")["summary"]
    sales, customers, returns = (figures[k] for k in ("sales", "customers", "returns"))
    forecast = figures["forecast"]
    compared = load("reconciliation/summary.json")
    assert sum(row["different"] for row in compared) == 0
    assert ai["answers_with_wrong_values"] == ai["answers_that_should_not_exist"] == 0
    lines = f"{quality['raw']['lines']:,}"
    values = f"{sum(row['compared'] for row in compared):,}"
    query_count = len(list((ROOT / "analytics/sql").glob("*.sql")))
    better = f"{forecast['better_than_last_week_pct']}%"
    right, answerable = ai["answerable"]["right"], ai["answerable"]["cases"]
    declined = ai["declined"]["cases"]
    assert ai["cases"] == answerable + declined
    assert ai["declined"]["right"] == declined
    assert ai["how_declined"]["refused"] + ai["how_declined"]["clarify"] == declined

    contains(
        readme,
        f"| {lines} | {query_count} | {values} | {better} |",
        f"{sales['net_change_pct']}%",
        f"£{-sales['known']:,}",
        f"{returns['two_largest_pct']}%",
        f"{customers['loyal_customers_pct']}% of known customers",
        f"{customers['loyal_sales_pct']}% of their net sales",
        f"{customers['lapsing_customers']} previously active",
        *(f"£{forecast[name]:,}" for name in ("chosen_error", "last_week_error", "regression_error")),
        f"evaluation of {ai['cases']} questions",
        f"{right} of {answerable} answerable questions",
        f"all {declined} unanswerable questions",
        f"All {len(load('insights.json')['reference'])} selected reference metrics",
    )

    # Detailed findings belong in the case study rather than the README.
    contains(
        case_study,
        lines,
        f"{sales['australia_largest_pct']}% of its sales",
        f"£{customers['difference_low']} and £{customers['difference_high']}",
    )

    with (ROOT / "artifacts/bi/customers_monthly.csv").open(encoding="utf-8", newline="") as file:
        missing_sales = sum(float(row["gross_sales_without_customer_id"]) for row in csv.DictReader(file))
    gross_sales = load("insights.json")["reference"]["Gross sales, whole period"]
    contains(
        final,
        f"{100 * missing_sales / gross_sales:.0f}% of gross sales have no customer ID",
        f"{right} of {answerable} right",
        f"{declined} of {declined} not answered",
        f"{ai['how_declined']['refused']} refused, {ai['how_declined']['clarify']} asked back",
    )


def test_documented_validation_counts():
    """Validate recorded data checks without requiring a duplicate README table."""
    final = read("docs/FINAL_RESULTS.md")
    quality = load("data-quality/summary.json")
    reconciled = load("reconciliation/summary.json")
    passed = sum(check["passed"] for check in quality["checks"])
    total = len(quality["checks"])
    values = sum(row["compared"] for row in reconciled)
    different = sum(row["different"] for row in reconciled)
    lines = quality["raw"]["lines"]
    contains(
        final,
        f"| Lines read, each with one status | {lines:,} of {lines:,} |",
        f"| Data quality checks | {passed} of {total} |",
        f"| Values equal to a separate calculation | {values - different:,} of {values:,} |",
    )
    # The reported test runs are historical measurements, not live CI results.
    for row in ("App, ", "Analysis, with PostgreSQL", "Dashboard in Chrome"):
        match = re.search(rf"^\| {re.escape(row)}[^|]*\| (\d+) of (\d+)", final, re.M)
        assert match is not None, row
        passed, run = map(int, match.groups())
        assert 0 <= passed <= run and run > 0, row


@pytest.mark.parametrize("page", PAGES)
def test_links(page):
    path = ROOT / page
    for link in re.findall(r"\]\(([^)#\s]+)\)", read(page)):
        if not link.startswith("http"):
            assert (path.parent / link).resolve().exists(), f"{page}: {link}"
