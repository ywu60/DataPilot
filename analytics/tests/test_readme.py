"""The figures in the README and the list of evidence are those of the saved results, and the links work."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGES = ("README.md", "docs/SKILL_EVIDENCE.md")


def load(name):
    return json.loads((ROOT / "artifacts" / name).read_text(encoding="utf-8"))


def test_figures():
    readme, evidence = ((ROOT / page).read_text(encoding="utf-8") for page in PAGES)
    figures, quality, ai = load("analysis/figures.json"), load("data-quality/summary.json"), load("ai-benchmark/agent.json")["summary"]
    sales, customers, returns = figures["sales"], figures["customers"], figures["returns"]
    compared = load("reconciliation/summary.json")
    assert sum(row["different"] for row in compared) == 0
    lines, values = f"{quality['raw']['lines']:,}", f"{sum(row['compared'] for row in compared):,}"
    right = ai["answerable"]["right"], ai["answerable"]["cases"]
    assert ai["answers_with_wrong_values"] == ai["answers_that_should_not_exist"] == 0
    better = f"{figures['forecast']['better_than_last_week_pct']}%"
    unknown = json.loads((ROOT / "artifacts/insights.json").read_text())["reference"]["Gross sales, whole period"]
    import csv

    with (ROOT / "artifacts/bi/customers_monthly.csv").open() as file:
        unknown = sum(float(row["gross_sales_without_customer_id"]) for row in csv.DictReader(file)) / unknown
    for text in (lines, values, f"{right[0]}/{right[1]} answerable", better, f"{sales['net_change_pct']}%", f"£{-sales['known']:,}", f"{returns['two_largest_pct']}%",
                 f"{customers['loyal_customers_pct']}%", f"{customers['loyal_sales_pct']}%", f"{customers['lapsing_customers']} previously active",
                 f"{sales['australia_largest_pct']}%", f"{100 * unknown:.0f}% of gross sales",
                 *(f"£{figures['forecast'][name]:,}" for name in ("chosen_error", "last_week_error", "regression_error")),
                 f"all {ai['declined']['cases']} unanswerable", f"{ai['how_declined']['refused']} refusals and {ai['how_declined']['clarify']} clarification"):
        assert text in readme, text
    for text in (lines, values, f"{right[0]} of {right[1]}", better, f"£{customers['difference_low']} to £{customers['difference_high']}"):
        assert text in evidence, text
    assert len(list((ROOT / "analytics/sql").glob("*.sql"))) == 16 and "| 16 |" in readme and "[16 queries]" in readme


def test_the_counts_in_the_readme_are_those_of_the_final_results():
    readme, final = ((ROOT / page).read_text(encoding="utf-8") for page in ("README.md", "docs/FINAL_RESULTS.md"))
    for name, row in (("Application tests", "App, "), ("Analytics tests with PostgreSQL", "Analysis, with PostgreSQL"),
                      ("Data quality", "Data quality checks"), ("Dashboard checks in Chrome", "Dashboard in Chrome")):
        passed, run = re.search(rf"^\| {row}[^|]*\| (\d+) of (\d+)", final, re.M).groups()
        assert f"| {name} | {passed}/{run} |" in readme, name
    assert "<!--" not in readme


@pytest.mark.parametrize("page", [*PAGES, *(f"docs/{path.name}" for path in sorted((ROOT / "docs").glob("*.md")) if path.name != "SKILL_EVIDENCE.md")])
def test_links(page):
    path = ROOT / page
    for link in re.findall(r"\]\(([^)#\s]+)", path.read_text(encoding="utf-8")):
        if not link.startswith("http"):
            assert (path.parent / link).resolve().exists(), link
