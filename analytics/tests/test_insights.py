"""The saved results for the app's page are the same as in the warehouse and in the case study."""

from __future__ import annotations

import csv
import json

import pytest

from analytics import export_insights

ROOT = export_insights.ROOT


def test_the_committed_file_is_up_to_date():
    saved = json.loads((ROOT / "artifacts/insights.json").read_text())
    now = export_insights.build()
    assert {**saved, "made_on": ""} == {**now, "made_on": ""}


def test_the_figures_equal_the_reference():
    data = export_insights.build()
    with (ROOT / "artifacts/bi/reference.csv").open() as file:
        reference = {row["figure"]: float(row["value"]) for row in csv.DictReader(file)}
    months = dict(data["months"])
    assert sum(months.values()) == pytest.approx(reference["Net sales, whole period"], abs=0.5)
    second = sum(value for month, value in months.items() if "2010-12" <= month <= "2011-11")
    assert second == pytest.approx(reference["Net sales, Dec 2010 - Nov 2011"], abs=0.5)
    assert dict(data["countries"])["Germany"] == pytest.approx(reference["Net sales, Germany"], abs=0.5)
    assert ["PAPER CRAFT , LITTLE BIRDIE", 80995, 0] in data["products"]
    retention = dict(data["retention"])
    assert (round(retention[1]), round(retention[12])) == (data["customers"]["month_1_pct"], data["customers"]["month_12_pct"])


def test_the_benchmark_belongs_to_the_frozen_questions():
    import hashlib

    frozen = hashlib.sha256((ROOT / "eval/benchmark_cases.json").read_bytes()).hexdigest()
    for mode in ("agent", "direct"):
        result = json.loads((ROOT / f"artifacts/ai-benchmark/{mode}.json").read_text())
        assert result["summary"]["suite_sha256"] == frozen and result["summary"]["complete"]
        assert result["summary"]["right"] == sum(case["right"] for case in result["cases"])
