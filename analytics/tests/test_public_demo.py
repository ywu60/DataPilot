"""The dashboard in docs/demo shows the saved results, and nothing that is old, private or invented."""

from __future__ import annotations

import csv
import json
import re

import pytest

from analytics import export_public_demo as demo

ROOT = demo.ROOT


@pytest.fixture(scope="module")
def files():
    return demo.build()


@pytest.fixture(scope="module")
def tables(files):
    return json.loads(files["data.js"].decode().removeprefix("window.DATAPILOT=").removesuffix(";\n"))


def test_the_committed_page_is_up_to_date(files):
    saved = {path.relative_to(demo.OUTPUT).as_posix(): path.read_bytes() for path in demo.OUTPUT.rglob("*") if path.is_file() and path.name != ".DS_Store"}
    assert sorted(saved) == sorted(files)
    assert [name for name in files if saved[name] != files[name]] == []


def test_the_sales_equal_the_reference(tables):
    with (ROOT / "artifacts/bi/reference.csv").open() as file:
        reference = {row["figure"]: float(row["value"]) for row in csv.DictReader(file)}

    def total(column, keep=lambda row: True):
        return round(sum(row[column] for row in tables["sales"] if keep(row)), 2)

    gross, returned, net, invoices = (total(column) for column in (2, 3, 4, 5))
    assert (net, gross, returned, invoices) == (18981298.10, 19700954.44, -719656.34, 39516)
    assert [reference[f"{name}, whole period"] for name in ("Net sales", "Gross sales", "Returns", "Sales invoices")] == [net, gross, returned, invoices]
    assert (round(gross / invoices, 2), round(-100 * returned / gross, 2)) == (498.56, 3.65)
    assert total(4, lambda row: row[1] == "Germany") == reference["Net sales, Germany"] == 375132.18
    assert total(5, lambda row: row[1] == "France") == reference["Sales invoices, France"]
    assert total(4, lambda row: row[6]) == 18539931.59  # complete months
    assert total(4, lambda row: row[0] < "2010-12-01") == reference["Net sales, Dec 2009 - Nov 2010"]
    assert total(4, lambda row: "2010-12-01" <= row[0] < "2011-12-01") == reference["Net sales, Dec 2010 - Nov 2011"]
    products = {row[0]: row for row in tables["products"]}
    assert products["23843"][3] == reference["Net units, product 23843"] and products["85123A"][4] == reference["Net sales, product 85123A"]
    assert round(sum(row[4] for row in tables["products"]), 2) == net
    assert sum(row[1] for row in tables["segments"]) == reference["Known customers with a purchase"]
    assert dict(tables["customers"])["2011-11-01"] == reference["Active customers, November 2011"]


def test_the_ai_examples_are_saved_answers(tables):
    cases = {case["id"]: case for case in json.loads((ROOT / "artifacts/ai-benchmark/agent.json").read_text())["cases"]}
    assert [example[0] for example in tables["ai"]] == ["E01", "E02", "E03", "E04", "E05"]
    for name, question, answer in tables["ai"]:
        assert cases[name]["right"] and cases[name]["dataset"] == "online-retail"
        assert (question, answer) == (cases[name]["turns"][0]["say"], cases[name]["turns"][0]["answer"])


def test_the_design_has_no_results_of_its_own():
    text = re.sub(r"\{\{\w+\}\}|<[^>]+>", " ", (demo.DESIGN / "index.html").read_text())
    assert set(re.findall(r"£?\d[\d,.]*%?", text)) == {"2009", "2010", "2011", "4.0", "01", "02", "03", "04"}


def test_nothing_private_and_no_other_address(files):
    text = "".join(files[name].decode() for name in ("index.html", "app.js", "style.css", "data.js"))
    addresses = set(re.findall(r"https?://[^\"'\s)]+", text))  # the others are in the notes about the fonts, and nothing is loaded from them
    assert {address for address in addresses if not re.search(r"sil\.org|rsms/inter|googlefonts", address)} == {"https://doi.org/10.24432/C5CG6D"}
    assert all(place.startswith("fonts/") for place in re.findall(r"url\(([^)]+)\)", files["style.css"].decode()))
    assert "{{" not in files["index.html"].decode()
    assert not re.search(r"/Users/|/private/|localhost|127\.0\.0\.1|customer_id", text)
    assert "<" not in files["data.js"].decode()


def test_old_results_are_not_shown(monkeypatch, capsys):
    results = json.loads((ROOT / "artifacts/insights.json").read_text())
    with pytest.raises(ValueError, match="out of date: artifacts/bi/cohorts.csv"):
        demo._check_state({**results, "inputs": {**results["inputs"], "artifacts/bi/cohorts.csv": "0"}})
    for state in ("stale", "changed", "unchecked"):
        monkeypatch.setattr(demo.insights, "report_states", lambda root: {"retail_report_final.xlsx": (state, "Its tables changed")})
        assert demo.main() == 1
        assert "retail_report_final.xlsx is not checked" in capsys.readouterr().err
