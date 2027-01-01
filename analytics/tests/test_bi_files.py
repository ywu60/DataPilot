"""The saved Excel report still fits the tables, and the Tableau workbook only uses columns that exist."""

from __future__ import annotations

import csv
import re
import subprocess
import warnings
import zipfile
from collections import defaultdict
from xml.etree import ElementTree

import openpyxl
import pytest

from analytics import build_dashboard, finish_workbook, record_reports
from analytics.record_reports import insights

ROOT = finish_workbook.ROOT
FINAL = ROOT / "artifacts/excel/retail_report_final.xlsx"
TABLES = ROOT / "artifacts/bi"


def rows(name):
    with (TABLES / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def table(sheet):
    lines = sheet.iter_rows(values_only=True)
    head = next(lines)
    return [dict(zip(head, line)) for line in lines]


@pytest.fixture(scope="module")
def report():
    """The file as Excel saved it, with its calculated values."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # openpyxl does not know slicers
        return openpyxl.load_workbook(FINAL, data_only=True)


def test_excel_calculated_every_check(report):
    sheet = report["Checks"]
    assert sheet["B20"].value == "14 of 14"
    for row, item in enumerate(rows("reference.csv"), start=5):
        assert sheet[f"A{row}"].value == item["figure"]
        assert sheet[f"B{row}"].value == pytest.approx(float(item["value"]), abs=0.005)
    errors = [f"{page.title}!{cell.coordinate}" for page in report for line in page.iter_rows() for cell in line if isinstance(cell.value, str) and cell.value.startswith("#")]
    assert not errors


def test_the_data_in_the_report_is_still_the_current_data(report):
    """If this fails, the tables have changed: make the report again, as described in docs/BI_GUIDE.md."""
    for page, name in (("Data sales", "sales_daily.csv"), ("Data customers", "customer_groups.csv")):
        lines = report[page].iter_rows(values_only=True)
        head, expected = next(lines), rows(name)
        assert list(head) == list(expected[0])
        for found, wanted in zip(lines, expected, strict=True):
            for value, text in zip(found, wanted.values(), strict=True):
                if isinstance(value, (int, float)):
                    assert value == pytest.approx(float(text))
                else:
                    assert str(value)[:10] == text[:10]


def test_the_products_and_months_in_the_report_are_the_current_ones(report):
    """These two pages are made from tables with more rows, so their sums are compared."""
    units, sales = defaultdict(int), defaultdict(float)
    for row in rows("products_monthly.csv"):
        units[row["stock_code"]] += int(row["net_units"])
        sales[row["stock_code"]] += float(row["net_sales"])
    found = table(report["Data products"])
    assert {str(row["stock_code"]) for row in found} == set(units)
    for row in found:
        assert row["net_units"] == units[str(row["stock_code"])]
        assert row["net_sales"] == pytest.approx(sales[str(row["stock_code"])], abs=0.005)
    months = {row["month"][:7]: row for row in rows("customers_monthly.csv")}
    found = table(report["Data months"])
    assert [str(row["month"])[:7] for row in found] == list(months)
    for row in found:
        assert row["active_customers"] == int(months[str(row["month"])[:7]]["active_customers"])


def test_the_pivot_tables_hold_excels_results(report):
    sales, groups = rows("sales_daily.csv"), rows("customer_groups.csv")
    page = {row[0]: row for row in report["Pivot sales"].iter_rows(min_row=10, max_col=5, values_only=True) if row[0]}
    for country in ("United Kingdom", "Germany", "Nigeria"):
        assert page[country][4] == pytest.approx(sum(float(row["net_sales"]) for row in sales if row["country"] == country))
    assert page["Grand Total"][4] == pytest.approx(18981298.10)
    assert len(page) == len({row["country"] for row in sales}) + 1
    top = [row[0] for row in report["Pivot sales"].iter_rows(min_row=10, max_row=20, min_col=8, max_col=8, values_only=True)]
    assert len(top) == 11 and top[-1] == "Grand Total" and "United Kingdom" not in top
    page = {row[0]: row for row in report["Pivot customers"].iter_rows(min_row=10, max_col=5, values_only=True) if row[0]}
    assert page["Grand Total"][1] == sum(int(row["customers"]) for row in groups) == 5852


def test_the_parts_are_real_and_hold_no_folder_of_the_author():
    with zipfile.ZipFile(FINAL) as file:
        names = file.namelist()
        assert sum(name.startswith("xl/pivotTables/pivotTable") for name in names) == 3
        assert sum(name.startswith("xl/pivotCache/pivotCacheRecords") for name in names) == 2  # only Excel writes these
        assert sum(name.startswith("xl/slicers/slicer") for name in names) == 1
        assert any(b"<c:pivotSource>" in file.read(name) for name in names if name.startswith("xl/charts/chart"))
        assert b"Microsoft" in file.read("docProps/app.xml")
        assert not [name for name in names if b"/Users/" in file.read(name)]


def test_finished_files_are_not_replaced_by_accident(tmp_path, capsys):
    for module in (finish_workbook, build_dashboard):
        path = tmp_path / "mine"
        path.write_bytes(b"my work")
        assert module.main(["--output", str(path)]) == 1
        assert path.read_bytes() == b"my work"
        assert "--replace" in capsys.readouterr().err
        assert module.main(["--output", str(path), "--replace"]) == 0
        assert zipfile.is_zipfile(path)
        path.unlink()


def test_the_dashboard_uses_only_existing_columns():
    for file, _, columns, calculated in build_dashboard.SOURCES.values():
        assert list(columns) == list(rows(file)[0]), file
        for formula, *_ in calculated.values():
            assert set(re.findall(r"\[(\w+)\]", formula)) <= set(columns), formula


def test_the_dashboard_is_complete():
    reference = rows("reference.csv")
    book = ElementTree.fromstring(build_dashboard.workbook(reference).encode())
    views = {view.get("name") for view in book.find("worksheets")}
    assert [board.get("name") for board in book.find("dashboards")] == ["Sales overview", "Products and countries", "Customers and data quality", "Checks"]
    for board in book.find("dashboards"):
        assert {zone.get("name") for zone in board.iter("zone") if zone.get("name")} <= views
    used = {zone.get("name") for zone in book.iter("zone") if zone.get("name")}
    assert used == views, "every sheet is on a page"
    compared = {figure for figures in build_dashboard.CHECKS.values() for figure in figures}
    assert compared == {row["figure"] for row in reference}
    for view in book.find("worksheets"):  # every field that is used is also declared
        declared = {item.get("name") for item in view.iter("column-instance")}
        text = (view.findtext("table/rows") or "") + (view.findtext("table/cols") or "")
        assert set(re.findall(r"\.(\[[a-z]+:[^\]]+\])", text)) <= declared, view.get("name")


def test_the_tableau_file_holds_the_current_data(tmp_path):
    """If this fails, the tables have changed: make the workbook again, as described in docs/BI_GUIDE.md."""
    from tableauhyperapi import Connection, HyperProcess, Telemetry

    with zipfile.ZipFile(TABLES / f"{build_dashboard.NAME}.twbx") as file:
        assert b"/Users/" not in file.read(f"{build_dashboard.NAME}.twb")
        file.extractall(tmp_path)
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hyper:
        for name, _, columns, _ in build_dashboard.SOURCES.values():
            with Connection(hyper.endpoint, tmp_path / f"Data/bi/{name[:-4]}.hyper") as connection:
                found = connection.execute_list_query('SELECT * FROM "Extract"."Extract"')
            change = {"integer": int, "real": float}
            expected = [[change.get(columns[key][0], str)(text) for key, text in row.items()] for row in rows(name)]
            shown = [[value if isinstance(value, (int, float)) else str(value) for value in row] for row in found]
            assert sorted(shown) == sorted(expected), name


def test_shared_filters_use_numbers_that_tableau_keeps():
    """Tableau loses a shared filter with the number 1 or 2, and then it changes only one chart."""
    with (TABLES / "reference.csv").open(encoding="utf-8", newline="") as file:
        text = build_dashboard.workbook(list(csv.DictReader(file)))
    numbers = set(re.findall(r'filter-group="(\d+)"', text))
    assert numbers and min(map(int, numbers)) >= 3


def test_the_record_covers_every_table_of_a_report(tmp_path, monkeypatch, capsys):
    made = record_reports.record()
    for name, entry in made["reports"].items():
        assert set(entry["inputs"]) == {f"artifacts/bi/{table}" for table in record_reports.TABLES[name]}
        assert set(entry["pictures"]) == set(insights.REPORTS[name])
    assert set(made["reports"]) == set(insights.REPORTS)
    monkeypatch.setattr(record_reports, "ROOT", tmp_path)
    monkeypatch.setattr(record_reports.subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 1))
    assert record_reports.main(["--opened-and-checked"]) == 1  # a failed test
    assert not list(tmp_path.iterdir())
    assert "nothing was recorded" in capsys.readouterr().err


def test_the_saved_tableau_file_kept_its_shared_filters():
    with zipfile.ZipFile(TABLES / f"{build_dashboard.NAME}.twbx") as file:
        text = file.read(f"{build_dashboard.NAME}.twb").decode()
    filters = [item for item in ElementTree.fromstring(text).iter("filter") if item.get("filter-group")]
    shared = defaultdict(int)
    for item in filters:
        shared[item.get("column")] += 1
    assert shared == {"[sales].[none:country:nk]": 6, "[sales].[none:date:qk]": 6}  # five figures and the line


def test_cleaning_removes_the_name_and_nothing_else(tmp_path):
    with zipfile.ZipFile(finish_workbook.ROOT / "artifacts/excel/retail_report_final.xlsx") as file:
        parts = {name: file.read(name) for name in file.namelist()}
    with zipfile.ZipFile(tmp_path / "saved.xlsx", "w") as file:
        for name, content in parts.items():  # as after saving in Excel
            content = re.sub(rb"(<cp:lastModifiedBy>)[^<]*", rb"\1A Person", content) if name == "docProps/core.xml" else content
            file.writestr(name, content.replace(b'refreshedBy="DataPilot"', b'refreshedBy="A Person"'))
    with zipfile.ZipFile(tmp_path / "saved.xlsx") as file:
        assert sum(b"A Person" in file.read(name) for name in file.namelist()) == 3
    finish_workbook.clean(tmp_path / "saved.xlsx")
    with zipfile.ZipFile(tmp_path / "saved.xlsx") as file:
        assert {name: file.read(name) for name in file.namelist()} == parts  # the finished file itself has no name either
