"""Tests with a small workbook whose results can be checked by hand. No internet or real data."""

from __future__ import annotations

import json

import psycopg
import pytest

from analytics.ingestion import load as loading
from analytics.ingestion.__main__ import main
from analytics.ingestion.classify import classify
from analytics.ingestion.quality import KNOWN_SOURCES, check, summarize
from analytics.ingestion.source import HEADERS, SourceError, checksum, read_workbook
from analytics.tests.small_data import FIRST, MUG, NOV, SECOND, workbook

@pytest.fixture
def lines(tmp_path):
    return classify(read_workbook(workbook(tmp_path / "retail.xlsx")))


def problems(lines):
    return [item["check"] for item in check(lines, "test") if not item["passed"]]


def test_every_line_gets_one_status(lines):
    assert lines["status"].tolist() == [
        "sale", "sale", "cancellation", "sale", "accounting_adjustment", "stock_adjustment", *["overlap_copy"] * 3,
        "sale", "sale", "sale", "zero_price", "sale", "sale", "cancellation"]
    assert problems(lines) == []


def test_summary_adds_up_and_has_no_customer_ids(lines):
    summary = summarize(lines, "test", check(lines, "test"))
    assert summary["raw"] == {"lines": 16, "value": "-23.499"}  # -41.70 + 9.10 + 9.101
    assert summary["after_removing_overlap"] == {"lines": 13, "value": "-32.599"}
    assert sum(row["lines"] for row in summary["status"].values()) == 16
    assert summary["status"]["sale"]["value"] == "168547.701"
    assert summary["status"]["cancellation"]["value"] == "-168479.800"
    assert summary["sales_without_customer"] == {"lines": 3, "value": "22.000"}
    assert summary["distinct_after_removing_overlap"]["customers"] == 3
    assert summary["period"]["last_month_complete"] is False
    assert not any(number in json.dumps(summary) for number in ("13085", "17850", "16446"))


def test_values_are_kept_as_written(lines):
    first, postage, copied = lines.iloc[0], lines.iloc[3], lines.iloc[6]
    assert (first.invoice, first.stock_code, first.price_milli, first.source_row) == ("489434", "85123A", 2550, 2)
    assert first.invoiced_at == NOV and lines.iloc[5].stock_code == "22086"
    assert postage.item_type == "charge" and postage.missing_customer and postage.unspecified_country
    assert copied.stock_code == "85123a " and copied.untidy_stock_code and copied.item_type == "merchandise"


def test_flags_do_not_remove_lines(lines):
    assert lines.index[lines["repeated_line"]].tolist() == [1, 11]
    assert lines.index[lines["extreme_quantity"]].tolist() == [14, 15]
    assert lines.index[lines["sub_penny_price"]].tolist() == [13]
    assert lines["item_type"].iloc[13] == "uncertain"


def test_each_repeated_line_needs_its_own_partner(tmp_path):
    lines = classify(read_workbook(workbook(tmp_path / "x.xlsx", second=[SECOND[0], SECOND[1], *SECOND[3:]])))
    assert lines["copy_of_row"].iloc[6:9].fillna(0).tolist() == [2, 3, 0]
    assert lines["status"].iloc[8] == "sale"  # kept, and reported
    assert "Every line in the repeated days has an equal partner" in problems(lines)


@pytest.mark.parametrize("row, broken", [
    ((489439, *MUG, -1, NOV, 2.55, 13085, "France"), "Every line has a known status"),
    (("X489439", *MUG, 1, NOV, 2.55, 13085, "France"), "Invoice numbers have six digits, with A or C at most"),
    ((489434, *MUG, 1, NOV, 2.55, 99999, "United Kingdom"), "Each invoice has one customer and one country"),
    ((489439, *MUG, 1, NOV, 2.55, 7, "France"), "Customer IDs have five digits or are missing"),
])
def test_bad_lines_are_reported(tmp_path, row, broken):
    assert broken in problems(classify(read_workbook(workbook(tmp_path / "x.xlsx", first=[*FIRST, row]))))


@pytest.mark.parametrize("row, message", [
    ((489439, *MUG, "many", NOV, 2.55, None, "France"), "no valid number for quantity, first in sheet 1, row 11"),
    ((489439, *MUG, 1.5, NOV, 2.55, None, "France"), "not a whole number"),
    ((489439, *MUG, 1, "soon", 2.55, None, "France"), "no valid date"),
    ((489439, *MUG, 1, NOV, 2.5555, None, "France"), "more than three decimals"),
    ((489439, *MUG, 1, NOV, None, None, "France"), "no value for price"),
])
def test_wrong_types_stop_the_run(tmp_path, row, message):
    with pytest.raises(SourceError, match=message):
        read_workbook(workbook(tmp_path / "x.xlsx", first=[*FIRST, row]))


def test_wrong_columns_stop_the_run(tmp_path, capsys):
    path = workbook(tmp_path / "x.xlsx", headers=("Order", *HEADERS[1:]))
    assert main(["--source", str(path), "--output", str(tmp_path / "out")]) == 1
    assert "unexpected columns" in capsys.readouterr().err and not (tmp_path / "out").exists()


def test_a_changed_row_count_is_noticed(lines, monkeypatch):
    monkeypatch.setitem(KNOWN_SOURCES, "test", {1: 9, 2: 8})
    assert problems(lines) == ["The sheets have the expected number of rows"]


def test_loading_twice_gives_the_same_tables(lines, database, tmp_path):
    source = summarize(lines, checksum(workbook(tmp_path / "x.xlsx")), [])["source"]
    query = "SELECT * FROM raw.invoice_line JOIN staging.line_status USING (sheet_id, source_row) ORDER BY 1, 2"
    found = []
    for _ in range(2):
        loading.load(database, lines, source)
        found.append(database.execute(query).fetchall())
    assert found[0] == found[1] and len(found[0]) == 16
    assert database.execute("SELECT count(*), sum(quantity * unit_price)::text FROM raw.invoice_line").fetchone() == (16, "-23.499")
    assert database.execute("SELECT count(*) FROM raw.source_file").fetchone() == (1,)


def test_a_failed_load_changes_nothing(lines, database):
    source = {"sha256": "x", "title": "x", "doi": "x", "licence": "x"}
    loading.load(database, lines, source)
    with pytest.raises(loading.LoadError):  # the sent totals no longer fit the sent lines
        loading.load(database, lines.assign(value_milli=lines["value_milli"] + 1), source)
    with pytest.raises(psycopg.Error):
        loading.load(database, lines.assign(status="unknown"), source)
    assert database.execute("SELECT count(*) FROM raw.invoice_line").fetchone() == (16,)
