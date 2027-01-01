"""Collect the results for the page "Insights" of the app in one small file.

Usage: python -m analytics.export_insights [--output FILE]

It reads only files in artifacts/, so it needs no database. The app notices when one of them changes later.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ("artifacts/bi/sales_daily.csv", "artifacts/bi/products_monthly.csv", "artifacts/bi/cohorts.csv", "artifacts/bi/reference.csv",
          "artifacts/data-quality/summary.json", "artifacts/analysis/figures.json", "artifacts/forecast/summary.json",
          "artifacts/forecast/forecasts.csv", "artifacts/ai-benchmark/agent.json", "artifacts/ai-benchmark/direct.json",
          "artifacts/reconciliation/summary.json", "artifacts/sql/benchmark.md")


def _rows(name: str) -> list[dict[str, str]]:
    with (ROOT / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _json(name: str) -> Any:
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def build() -> dict[str, Any]:
    months: dict[str, Decimal] = defaultdict(Decimal)
    countries: dict[str, Decimal] = defaultdict(Decimal)
    for row in _rows("artifacts/bi/sales_daily.csv"):
        months[row["date"][:7]] += Decimal(row["net_sales"])
        countries[row["country"]] += Decimal(row["net_sales"])
    products: dict[str, list[Any]] = {}
    for row in _rows("artifacts/bi/products_monthly.csv"):
        entry = products.setdefault(row["stock_code"], [row["description"], 0, 0])
        entry[1] += int(row["gross_units"])
        entry[2] += int(row["net_units"])
    cohorts: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for row in _rows("artifacts/bi/cohorts.csv"):
        # The first month also has customers who bought before the data starts, so they are not new.
        if row["cohort_month"] > "2009-12-01" and 1 <= int(row["months_since_first"]) <= 12:
            cohorts[int(row["months_since_first"])][0] += int(row["active_customers"])
            cohorts[int(row["months_since_first"])][1] += int(row["cohort_size"])
    forecast, quality = _json("artifacts/forecast/summary.json"), _json("artifacts/data-quality/summary.json")
    chosen = forecast["chosen_on_earlier_weeks"]
    abroad = sorted(((name, value) for name, value in countries.items() if name != "United Kingdom"), key=lambda item: -item[1])
    figures = _json("artifacts/analysis/figures.json")
    results = {mode: _json(f"artifacts/ai-benchmark/{mode}.json") for mode in ("agent", "direct")}
    ai = {mode: result["summary"] for mode, result in results.items()}
    compared = _json("artifacts/reconciliation/summary.json")
    both = {case["id"] for case in results["direct"]["cases"]}  # the questions that were asked in both styles
    return {
        "version": 2, "made_on": date.today().isoformat(),
        "inputs": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in INPUTS},
        "source": {"title": quality["source"]["title"], "author": quality["source"]["author"], "doi": quality["source"]["doi"],
                   "first": quality["period"]["first"][:10], "last": quality["period"]["last"][:10]},
        "reference": {row["figure"]: float(row["value"]) for row in _rows("artifacts/bi/reference.csv")},
        "sales": figures["sales"], "customers": figures["customers"], "returns": figures["returns"],
        "months": [[name, float(value)] for name, value in sorted(months.items())],
        "countries": [[name, float(value)] for name, value in abroad[:8]],
        "products": sorted(products.values(), key=lambda entry: -entry[1])[:10],
        "retention": [[month, round(100 * active / size, 1)] for month, (active, size) in sorted(cohorts.items())],
        "forecast": {
            "chosen": chosen, "from": forecast["test_from"], "to": forecast["test_to"], "band_inside_pct": figures["forecast"]["band_pct"],
            "errors": [[name, row["mae"], round(100 * row["wape"], 1)] for name, row in forecast["test"].items()],
            "weeks": [[row["week"], float(row["actual"]), float(row["forecast"])] for row in _rows("artifacts/forecast/forecasts.csv")
                      if row["method"] == chosen and row["weeks_ahead"] == "4" and row["part"] == "test"]},
        "quality": [[name, row["lines"], row["meaning"]] for name, row in quality["status"].items() if row["lines"]],
        "raw_lines": quality["raw"]["lines"],
        "checks": {"rules": len(quality["checks"]), "rules_passed": sum(check["passed"] for check in quality["checks"]),
                   "compared": sum(row["compared"] for row in compared), "different": sum(row["different"] for row in compared)},
        "speed": [[name, float(before), float(after)] for name, before, after in re.findall(
            r"^\| ([^|]+) \| ([\d.]+) ms [^|]*\| ([\d.]+) ms ", (ROOT / "artifacts/sql/benchmark.md").read_text(encoding="utf-8"), re.M)],
        "ai_same_questions": {mode: sum(case["right"] for case in result["cases"] if case["id"] in both) for mode, result in results.items()},
        "ai": {mode: {key: summary[key] for key in (
            "planner", "started", "cases", "right", "answerable", "declined", "by_type", "answers", "answers_with_wrong_values",
            "answers_that_should_not_exist", "figures_without_evidence", "how_declined", "needless_questions", "refused_although_answerable",
            "stored_data_unchanged", "seconds_p50", "seconds_p95") if key in summary} for mode, summary in ai.items()},
    }


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.export_insights", description=__doc__.split("\n")[0])
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/insights.json")
    output = parser.parse_args(arguments).output
    try:
        snapshot = build()
    except (OSError, KeyError, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    output.write_text(json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
