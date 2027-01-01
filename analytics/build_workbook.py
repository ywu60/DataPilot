"""Build the Excel report from the tables in artifacts/bi. All results in it are formulas.

Usage: python -m analytics.build_workbook [--input FOLDER] [--output FILE]

Excel calculates the formulas when the file is opened. Save your own version under another name,
because this program replaces the file.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo

ROOT = Path(__file__).resolve().parents[1]
MONEY, COUNT, SHARE, MONTH, DAY = "£#,##0;-£#,##0;-", "#,##0;-#,##0;-", "0.0%", "mmm yyyy", "yyyy-mm-dd"
TITLE, BOLD, NOTE = Font(name="Arial", size=16, bold=True), Font(name="Arial", size=10, bold=True), Font(name="Arial", size=9, color="666666")
NORMAL, INPUT = Font(name="Arial", size=10), Font(name="Arial", size=10, color="0000FF")
HEAD, YELLOW = PatternFill("solid", fgColor="DCE9FB"), PatternFill("solid", fgColor="FFFF00")
GREEN, RED = PatternFill("solid", bgColor="C9EBCB"), PatternFill("solid", bgColor="F8C9C9")


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def value(name: str, text: str):
    """The cell value of a field: text columns stay text, such as the stock code 85048."""
    if name in ("date", "month", "cohort_month"):
        return date.fromisoformat(text)
    if name in ("country", "period", "complete_month", "stock_code", "description", "segment", "query", "figure"):
        return text
    return float(text) if "." in text else int(text)


def data_sheet(book: Workbook, name: str, table: str, rows: list[dict]) -> None:
    """A plain sheet with an Excel table, so that formulas and pivot tables can use its name."""
    sheet = book.create_sheet(name)
    columns = list(rows[0])
    sheet.append(columns)
    for row in rows:
        sheet.append([value(column, row[column]) for column in columns])
    for number, column in enumerate(columns, start=1):
        letter = get_column_letter(number)
        sheet.column_dimensions[letter].width = 38 if column == "description" else max(13, len(column) + 3)
        style = DAY if column in ("date", "month") else None
        for cell in sheet[letter][1:]:
            cell.font = NORMAL
            if style:
                cell.number_format = style
            elif isinstance(cell.value, float):
                cell.number_format = "#,##0.00"
    block = Table(displayName=table, ref=f"A1:{get_column_letter(len(columns))}{len(rows) + 1}")
    block.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=False)
    sheet.add_table(block)
    sheet.freeze_panes = "A2"


def page(book: Workbook, name: str, title: str, note: str, widths: list[int]):
    sheet = book.create_sheet(name)
    sheet.sheet_view.showGridLines = False
    sheet["A1"], sheet["A2"] = title, note
    sheet["A1"].font, sheet["A2"].font = TITLE, NOTE
    for number, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(number)].width = width
    return sheet


def head(sheet, row: int, names: list[str]) -> None:
    for column, name in enumerate(names, start=1):
        cell = sheet.cell(row, column, name)
        cell.font, cell.fill = BOLD, HEAD
        cell.alignment = Alignment(horizontal="left" if column == 1 else "right", wrap_text=True, vertical="top")


def put(sheet, place: str, content, style: str | None = None, font: Font = NORMAL) -> None:
    sheet[place] = content
    sheet[place].font = font
    if style:
        sheet[place].number_format = style


def read_me(book: Workbook) -> None:
    sheet = book.active
    sheet.title = "Read me"
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 20, 105
    sheet["A1"] = "Retail sales report"
    sheet["A1"].font = TITLE
    lines = [
        ("What it shows", "Product sales of a UK online retailer from 1 December 2009 to 9 December 2011, in pounds."),
        ("Yellow cells", "Change these: the period and country on “Summary” and the stock code on “Products”. Example: from 2011-01-01, to 2011-03-01, Germany."),
        ("Gross sales", "Quantity × price of products on normal invoices, before returns. Without postage, fees and other charges."),
        ("Returns", "Returned goods and cancelled orders, as a negative value. The data does not tell them apart."),
        ("Net sales", "Gross sales + returns. Not revenue in the accounting sense, and not profit: the data has no costs."),
        ("Order value", "Gross sales ÷ sales invoices."),
        ("December 2011", "Has only nine days. Do not compare it with other months."),
        ("Customers", "13% of gross sales have no customer ID and are missing in customer figures. Active customers of several months cannot be added up."),
        ("Known problem", "A cancelled order of £38,970 was booked under another code and is still contained in June 2011."),
        ("Checks", "The sheet “Checks” compares this workbook with the database. All rows must say OK."),
        ("Data", "Online Retail II by Daqing Chen, UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D, CC BY 4.0. Historical data."),
    ]
    for row, (name, text) in enumerate(lines, start=3):
        sheet.cell(row, 1, name).font = BOLD
        cell = sheet.cell(row, 2, text)
        cell.font, cell.alignment = NORMAL, Alignment(wrap_text=True, vertical="top")


def summary(book: Workbook, countries: list[str], months: list[str]) -> None:
    sheet = page(book, "Summary", "Sales summary", "Change the yellow cells. The comparison is the same period one year earlier.", [30, 18, 18, 14])
    names = ("From month", date(2010, 12, 1)), ("To month", date(2011, 11, 1)), ("Country", "All")
    for row, (name, start) in enumerate(names, start=4):
        put(sheet, f"A{row}", name, font=BOLD)
        put(sheet, f"B{row}", start, MONTH if row < 6 else None, INPUT)
        sheet[f"B{row}"].fill = YELLOW
        sheet[f"B{row}"].alignment = Alignment(horizontal="right")
    month_list = DataValidation(type="list", formula1=f"Monthly!$A$5:$A${len(months) + 4}", allow_blank=False)
    country_list = DataValidation(type="list", formula1=f"Countries!$A$4:$A${len(countries) + 4}", allow_blank=False)
    sheet.add_data_validation(month_list)
    sheet.add_data_validation(country_list)
    month_list.add("B4:B5")
    country_list.add("B6")
    put(sheet, "C4", '=IF(B5<B4,"“To” is before “From”",IF(B5>=DATE(2011,12,1),"December 2011 has only nine days",""))', font=NOTE)
    put(sheet, "C5", '=IF(EDATE(B4,-12)<DATE(2009,12,1),"The data does not cover the whole year before","")', font=NOTE)

    head(sheet, 8, ["", "Chosen period", "One year earlier", "Change"])
    for row, (name, column) in enumerate((("Gross sales", "gross_sales"), ("Returns", "returns"), ("Net sales", "net_sales"),
                                          ("Sales invoices", "sales_invoices"), ("Units sold", "gross_units")), start=9):
        put(sheet, f"A{row}", name)
        for letter, back in (("B", 0), ("C", -12)):
            # The criterion "*" accepts every country.
            put(sheet, f"{letter}{row}", f'=SUMIFS(Sales[{column}],Sales[date],">="&EDATE($B$4,{back}),Sales[date],"<"&EDATE($B$5,{back + 1}),'
                f'Sales[country],IF($B$6="All","*",$B$6))', MONEY if row < 12 else COUNT)
    put(sheet, "A14", "Order value")
    put(sheet, "A15", "Returns, share of gross sales")
    for letter in "BC":
        put(sheet, f"{letter}14", f"=IF({letter}12=0,0,{letter}9/{letter}12)", "£#,##0.00")
        put(sheet, f"{letter}15", f"=IF({letter}9=0,0,-{letter}10/{letter}9)", SHARE)
    for row in range(9, 15):
        put(sheet, f"D{row}", f'=IF($C$5<>"","n/a",IF(C{row}=0,"n/a",B{row}/C{row}-1))', "+0.0%;-0.0%;0.0%")
        sheet[f"D{row}"].alignment = Alignment(horizontal="right")
    sheet.conditional_formatting.add("D9", CellIsRule(operator="lessThan", formula=["0"], fill=RED))
    sheet.conditional_formatting.add("D11:D14", CellIsRule(operator="lessThan", formula=["0"], fill=RED))


def monthly(book: Workbook, months: list[str]) -> None:
    sheet = page(book, "Monthly", "Sales by month", "All countries. Grey: a month with only part of its days.", [14, 15, 15, 15, 12, 14, 13, 14, 14])
    head(sheet, 4, ["Month", "Gross sales", "Returns", "Net sales", "Invoices", "Order value", "Returns %", "Active customers", "Against last year"])
    for row, month in enumerate(months, start=5):
        put(sheet, f"A{row}", date.fromisoformat(month), MONTH)
        for letter, column, style in (("B", "gross_sales", MONEY), ("C", "returns", MONEY), ("D", "net_sales", MONEY), ("E", "sales_invoices", COUNT)):
            put(sheet, f"{letter}{row}", f'=SUMIFS(Sales[{column}],Sales[date],">="&$A{row},Sales[date],"<"&EDATE($A{row},1))', style)
        put(sheet, f"F{row}", f"=IF(E{row}=0,0,B{row}/E{row})", "£#,##0.00")
        put(sheet, f"G{row}", f"=IF(B{row}=0,0,-C{row}/B{row})", SHARE)
        put(sheet, f"H{row}", f"=INDEX(CustomersMonthly[active_customers],MATCH($A{row},CustomersMonthly[month],0))", COUNT)
        if row >= 17 and month < "2011-12-01":
            put(sheet, f"I{row}", f"=IF(D{row - 12}=0,0,D{row}/D{row - 12}-1)", "+0.0%;-0.0%;0.0%")
    last = len(months) + 4
    sheet.conditional_formatting.add(f"A5:I{last}", FormulaRule(formula=["$A5>=DATE(2011,12,1)"], font=Font(color="999999")))
    sheet.conditional_formatting.add(f"I17:I{last}", CellIsRule(operator="lessThan", formula=["0"], fill=RED))
    sheet.freeze_panes = "B5"
    chart = LineChart()
    chart.title, chart.height, chart.width, chart.roundedCorners = "Net sales by month, without December 2011", 8, 20, False
    chart.add_data(Reference(sheet, min_col=4, min_row=5, max_row=last - 1), titles_from_data=False)
    chart.set_categories(Reference(sheet, min_col=1, min_row=5, max_row=last - 1))
    chart.legend, chart.title.overlay = None, False
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.x_axis.number_format, chart.y_axis.number_format = "mmm yy", "£#,##0"
    chart.y_axis.scaling.min = 0
    line = chart.series[0]
    line.graphicalProperties.line.solidFill, line.graphicalProperties.line.width, line.smooth = "257DE0", 25400, False
    sheet.add_chart(chart, "K4")


def countries_page(book: Workbook, countries: list[str]) -> None:
    sheet = page(book, "Countries", "Sales by country", "Whole period, sorted by net sales.", [24, 15, 15, 15, 12, 14, 13, 13])
    head(sheet, 3, ["Country", "Gross sales", "Returns", "Net sales", "Invoices", "Order value", "Share of net", "Days with sales"])
    for row, country in enumerate(["All", *countries], start=4):
        put(sheet, f"A{row}", country, font=BOLD if row == 4 else NORMAL)
        where = 'IF($A{0}="All","*",$A{0})'.format(row)
        for letter, column, style in (("B", "gross_sales", MONEY), ("C", "returns", MONEY), ("D", "net_sales", MONEY), ("E", "sales_invoices", COUNT)):
            put(sheet, f"{letter}{row}", f"=SUMIFS(Sales[{column}],Sales[country],{where})", style)
        put(sheet, f"F{row}", f"=IF(E{row}=0,0,B{row}/E{row})", "£#,##0.00")
        put(sheet, f"G{row}", f"=IF($D$4=0,0,D{row}/$D$4)", SHARE)
        if row > 4:  # several countries can share a day, so a total would count days twice
            put(sheet, f"H{row}", f'=COUNTIFS(Sales[country],$A{row},Sales[sales_invoices],">0")', COUNT)
    sheet.conditional_formatting.add(f"G6:G{len(countries) + 4}", DataBarRule("num", 0, "max", None, color="84B9F3"))
    sheet.freeze_panes = "B4"


def products_page(book: Workbook, products: list[dict]) -> None:
    sheet = page(book, "Products", "Products", "Enter a stock code in the yellow cell, such as 23843 or 85123A.", [10, 14, 42, 15, 15, 15, 13, 13])
    put(sheet, "A4", "Stock code", font=BOLD)
    put(sheet, "B4", "23843", "@", INPUT)
    sheet["B4"].fill = YELLOW
    fields = [("Description", "description", None), ("Gross sales", "gross_sales", MONEY), ("Returns", "returns", MONEY), ("Net sales", "net_sales", MONEY),
              ("Units sold", "gross_units", COUNT), ("Units after returns", "net_units", COUNT)]
    for row, (name, column, style) in enumerate(fields, start=5):
        put(sheet, f"A{row}", name)
        # &"" turns a code typed as a number into text, like the codes in the data.
        put(sheet, f"C{row}", f'=IFERROR(INDEX(Products[{column}],MATCH($B$4&"",Products[stock_code],0)),"Not found")', style)
        sheet[f"C{row}"].alignment = Alignment(horizontal="left")
    head(sheet, 13, ["Rank", "Stock code", "Description", "Gross sales", "Returns", "Net sales", "Units sold", "After returns"])
    put(sheet, "A12", "Top 20 by units sold, before returns. Red: most of the units came back.", font=NOTE)
    for row in range(14, 14 + min(20, len(products))):
        put(sheet, f"A{row}", row - 13)
        for letter, column, style in (("B", "stock_code", None), ("C", "description", None), ("D", "gross_sales", MONEY), ("E", "returns", MONEY),
                                      ("F", "net_sales", MONEY), ("G", "gross_units", COUNT), ("H", "net_units", COUNT)):
            put(sheet, f"{letter}{row}", f"=INDEX(Products[{column}],MATCH($A{row},Products[rank_gross_units],0))", style)
    sheet.conditional_formatting.add("A14:H33", FormulaRule(formula=["AND($G14>0,$H14<$G14/2)"], fill=RED))


def checks(book: Workbook, reference: list[dict]) -> None:
    sheet = page(book, "Checks", "Comparison with the database", "“Database” was calculated from single invoice lines with the query on the right.", [36, 18, 18, 14, 10, 110])
    formulas = {
        "Gross sales, whole period": "=Countries!B4", "Returns, whole period": "=Countries!C4", "Net sales, whole period": "=Countries!D4",
        "Sales invoices, whole period": "=Countries!E4",
        "Net sales, Dec 2009 - Nov 2010": "=SUM(Monthly!D5:D16)", "Net sales, Dec 2010 - Nov 2011": "=SUM(Monthly!D17:D28)",
        "Gross sales, November 2011": "=INDEX(Monthly!B5:B29,MATCH(DATE(2011,11,1),Monthly!A5:A29,0))",
        "Active customers, November 2011": "=INDEX(Monthly!H5:H29,MATCH(DATE(2011,11,1),Monthly!A5:A29,0))",
        "Net sales, Germany": '=SUMIFS(Countries!D5:D60,Countries!A5:A60,"Germany")', "Sales invoices, France": '=SUMIFS(Countries!E5:E60,Countries!A5:A60,"France")',
        "Net units, product 23843": '=INDEX(Products[net_units],MATCH("23843",Products[stock_code],0))',
        "Net sales, product 85123A": '=INDEX(Products[net_sales],MATCH("85123A",Products[stock_code],0))',
        "Known customers with a purchase": "=SUM(CustomerGroups[customers])", "Customers with two or more orders": "=SUM(CustomerGroups[repeat_customers])",
    }
    head(sheet, 4, ["Figure", "This workbook", "Database", "Difference", "Result", "Query"])
    for row, item in enumerate(reference, start=5):
        put(sheet, f"A{row}", item["figure"])
        put(sheet, f"B{row}", formulas[item["figure"]], "#,##0.00" if "." in item["value"] else "#,##0")
        put(sheet, f"C{row}", value("value", item["value"]), sheet[f"B{row}"].number_format, INPUT)
        put(sheet, f"D{row}", f"=ROUND(B{row}-C{row},2)", "0.00")
        put(sheet, f"E{row}", f'=IF(D{row}=0,"OK","CHECK")', font=BOLD)  # exact to the penny
        put(sheet, f"F{row}", item["query"], font=NOTE)
    last = len(reference) + 4
    put(sheet, f"A{last + 2}", "Rows that are OK", font=BOLD)
    put(sheet, f"B{last + 2}", f'=COUNTIF(E5:E{last},"OK")&" of "&ROWS(E5:E{last})', font=BOLD)
    sheet.conditional_formatting.add(f"E5:E{last}", CellIsRule(operator="equal", formula=['"OK"'], fill=GREEN))
    sheet.conditional_formatting.add(f"E5:E{last}", CellIsRule(operator="equal", formula=['"CHECK"'], fill=RED))


def total_products(rows: list[dict]) -> list[dict]:
    """One row for each product over the whole period, with a rank without ties."""
    totals: dict[str, dict] = {}
    for row in rows:
        product = totals.setdefault(row["stock_code"], {"stock_code": row["stock_code"], "description": row["description"],
                                                        "gross_sales": 0, "returns": 0, "net_sales": 0, "gross_units": 0, "net_units": 0})
        for name in ("gross_sales", "returns", "net_sales"):
            product[name] += round(float(row[name]) * 100)
        for name in ("gross_units", "net_units"):
            product[name] += int(row[name])
    ordered = sorted(totals.values(), key=lambda product: (-product["gross_units"], product["stock_code"]))
    return [{**{name: f"{amount / 100:.2f}" if name in ("gross_sales", "returns", "net_sales") else str(amount)
                for name, amount in product.items()}, "rank_gross_units": str(rank)} for rank, product in enumerate(ordered, start=1)]


def build(folder: Path) -> Workbook:
    sales, by_month = read(folder / "sales_daily.csv"), read(folder / "customers_monthly.csv")
    products, groups = total_products(read(folder / "products_monthly.csv")), read(folder / "customer_groups.csv")
    months = [row["month"] for row in by_month]
    net: dict[str, float] = {}
    for row in sales:
        net[row["country"]] = net.get(row["country"], 0) + float(row["net_sales"])
    countries = sorted(net, key=lambda country: -net[country])

    book = Workbook()
    read_me(book)
    summary(book, countries, months)
    monthly(book, months)
    countries_page(book, countries)
    products_page(book, products)
    checks(book, read(folder / "reference.csv"))
    data_sheet(book, "Data sales", "Sales", sales)
    data_sheet(book, "Data products", "Products", products)
    data_sheet(book, "Data months", "CustomersMonthly", by_month)
    data_sheet(book, "Data customers", "CustomerGroups", groups)
    book.calculation.fullCalcOnLoad = True
    return book


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.build_workbook", description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "artifacts/bi")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/excel/retail_report.xlsx")
    options = parser.parse_args(arguments)
    if not (options.input / "reference.csv").is_file():
        print("The tables are missing. Run python -m analytics.export_bi first.", file=sys.stderr)
        return 1
    options.output.parent.mkdir(parents=True, exist_ok=True)
    build(options.input).save(options.output)
    print(f"Wrote {options.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
