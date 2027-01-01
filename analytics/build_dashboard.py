"""Make the Tableau workbook from the tables in artifacts/bi.

Usage: python -m analytics.build_dashboard [--input FOLDER] [--output FILE] [--replace]

It writes a normal packaged workbook (.twbx) with three dashboards and a page that compares 14 figures with the database.
Tableau calculates everything from the packaged tables. Open the file in Tableau to check it. An existing file stays,
because it may have been changed in Tableau; --replace starts again.
"""

from __future__ import annotations

import argparse
import csv
import sys
import tempfile
import uuid
import zipfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr as q

ROOT = Path(__file__).resolve().parents[1]
NAME = "DataPilot_Retail_Analytics"
MONEY, CENTS = 'c"£"#,##0;-"£"#,##0', 'c"£"#,##0.00;-"£"#,##0.00'
COUNT, SHARE = "n#,##0;-#,##0", "p0.0%"
LIGHT, DARK, GREY, ORANGE = "#9db7d9", "#1f5fa8", "#b8bec6", "#d98e32"
YEAR_1, YEAR_2, REST = "Dec 2009 - Nov 2010", "Dec 2010 - Nov 2011", "Dec 2011 (9 days)"

# Tables: file, then column: (type, measure or dimension, format). Calculated fields: title: (formula, type, format, already a total).
SOURCES = {
    "sales": ("sales_daily.csv", "Sales by day and country", {
        "date": ("date", "dimension", ""), "country": ("string", "dimension", ""), "gross_sales": ("real", "measure", MONEY), "returns": ("real", "measure", MONEY),
        "net_sales": ("real", "measure", MONEY), "sales_invoices": ("integer", "measure", COUNT), "gross_units": ("integer", "measure", COUNT),
        "returned_units": ("integer", "measure", COUNT), "complete_month": ("string", "dimension", ""), "period": ("string", "dimension", "")}, {
        "Average order value": ("SUM([gross_sales]) / SUM([sales_invoices])", "real", CENTS, True),
        "Return value rate": ("-SUM([returns]) / SUM([gross_sales])", "real", SHARE, True),
        "Month on one axis": (f"DATE(DATEADD('year', IIF([period] = '{YEAR_1}', 1, 0), [date]))", "date", "", False),
        "Home or abroad": ("IF [country] = 'United Kingdom' THEN 'United Kingdom' ELSE 'Other countries' END", "string", "", False),
        "Gross sales, whole period": ("SUM([gross_sales])", "real", CENTS, True), "Returns, whole period": ("SUM([returns])", "real", CENTS, True),
        "Net sales, whole period": ("SUM([net_sales])", "real", CENTS, True), "Sales invoices, whole period": ("SUM([sales_invoices])", "integer", COUNT, True),
        "Net sales, Dec 2009 - Nov 2010": (f"SUM(IF [period] = '{YEAR_1}' THEN [net_sales] END)", "real", CENTS, True),
        "Net sales, Dec 2010 - Nov 2011": (f"SUM(IF [period] = '{YEAR_2}' THEN [net_sales] END)", "real", CENTS, True),
        "Gross sales, November 2011": ("SUM(IF DATETRUNC('month', [date]) = #2011-11-01# THEN [gross_sales] END)", "real", CENTS, True),
        "Net sales, Germany": ("SUM(IF [country] = 'Germany' THEN [net_sales] END)", "real", CENTS, True),
        "Sales invoices, France": ("SUM(IF [country] = 'France' THEN [sales_invoices] END)", "integer", COUNT, True)}),
    "customers": ("customers_monthly.csv", "Customers by month", {
        "month": ("date", "dimension", ""), "active_customers": ("integer", "measure", COUNT), "gross_sales_without_customer_id": ("real", "measure", MONEY),
        "gross_sales": ("real", "measure", MONEY), "complete_month": ("string", "dimension", "")}, {
        "Share without customer ID": ("SUM([gross_sales_without_customer_id]) / SUM([gross_sales])", "real", SHARE, True),
        "Active customers, November 2011": ("SUM(IF [month] = #2011-11-01# THEN [active_customers] END)", "integer", COUNT, True)}),
    "products": ("products_monthly.csv", "Products by month", {
        "month": ("date", "dimension", ""), "stock_code": ("string", "dimension", ""), "description": ("string", "dimension", ""), "gross_sales": ("real", "measure", MONEY),
        "returns": ("real", "measure", MONEY), "net_sales": ("real", "measure", MONEY), "gross_units": ("integer", "measure", COUNT), "net_units": ("integer", "measure", COUNT)}, {
        "Product": ("[description] + ' (' + [stock_code] + ')'", "string", "", False),
        "Return value rate": ("-SUM([returns]) / SUM([gross_sales])", "real", SHARE, True),
        "Net units, product 23843": ("SUM(IF [stock_code] = '23843' THEN [net_units] END)", "integer", "n#,##0;-#,##0;0", True),
        "Net sales, product 85123A": ("SUM(IF [stock_code] = '85123A' THEN [net_sales] END)", "real", CENTS, True)}),
    "groups": ("customer_groups.csv", "Customer groups", {
        "segment": ("string", "dimension", ""), "recency_score": ("integer", "dimension", ""), "frequency_score": ("integer", "dimension", ""),
        "monetary_score": ("integer", "dimension", ""), "customers": ("integer", "measure", COUNT), "net_sales": ("real", "measure", MONEY),
        "sales_invoices": ("integer", "measure", COUNT), "repeat_customers": ("integer", "measure", COUNT)}, {
        "Share of customers": ("SUM([customers]) / MIN({ FIXED : SUM([customers]) })", "real", SHARE, True),
        "Share of net sales": ("SUM([net_sales]) / MIN({ FIXED : SUM([net_sales]) })", "real", SHARE, True),
        "Repeat purchase rate": ("SUM([repeat_customers]) / SUM([customers])", "real", SHARE, True),
        "Known customers with a purchase": ("SUM([customers])", "integer", COUNT, True),
        "Customers with two or more orders": ("SUM([repeat_customers])", "integer", COUNT, True)}),
    "cohorts": ("cohorts.csv", "Customers by first month", {
        "cohort_month": ("date", "dimension", ""), "months_since_first": ("integer", "dimension", ""), "cohort_size": ("integer", "measure", COUNT),
        "active_customers": ("integer", "measure", COUNT), "retention_rate": ("real", "measure", SHARE)}, {
        "Retention": ("SUM([active_customers]) / SUM([cohort_size])", "real", "p0%", True),
        "Later month": ("[months_since_first] > 0", "boolean", "", False)}),
    "lines": ("line_status.csv", "Lines of the source", {
        "used_for": ("string", "dimension", ""), "status": ("string", "dimension", ""), "item_type": ("string", "dimension", ""),
        "lines": ("integer", "measure", COUNT), "line_value": ("real", "measure", MONEY)}, {}),
}
CHECKS = {"sales": ["Gross sales, whole period", "Returns, whole period", "Net sales, whole period", "Sales invoices, whole period", "Net sales, Dec 2009 - Nov 2010",
                    "Net sales, Dec 2010 - Nov 2011", "Gross sales, November 2011", "Net sales, Germany", "Sales invoices, France"],
          "products": ["Net units, product 23843", "Net sales, product 85123A"], "customers": ["Active customers, November 2011"],
          "groups": ["Known customers with a purchase", "Customers with two or more orders"]}


def key(source: str, field: str) -> str:
    """The internal name of a column or calculated field."""
    calculated = list(SOURCES[source][3])
    return f"[Calculation_{source}_{calculated.index(field) + 1}]" if field in calculated else f"[{field}]"


def pill(source: str, field: str) -> tuple[str, str]:
    """A field as it is used in a view: 'sum net_sales', 'month date', 'day date', 'name country' or a calculated total.

    Returns its full name and the element that declares it.
    """
    how, _, name = field.partition(" ")
    ways = {"sum": ("Sum", "sum", "qk", "quantitative"), "month": ("Month-Trunc", "tmn", "qk", "quantitative"), "monthname": ("Month-Trunc", "tmn", "ok", "ordinal"),
            "day": ("None", "none", "qk", "quantitative"), "name": ("None", "none", "nk", "nominal"), "number": ("None", "none", "ok", "ordinal"),
            "total": ("User", "usr", "qk", "quantitative")}
    derivation, short, suffix, kind = ways[how]
    column = key(source, name)
    instance = f"[{short}:{column[1:-1]}:{suffix}]"
    return f"[{source}].{instance}", f'<column-instance column="{column}" derivation="{derivation}" name="{instance}" pivot="key" type="{kind}"/>'


def column(source: str, field: str) -> str:
    _, _, columns, calculated = SOURCES[source]
    if field in columns:
        data, role, style = columns[field]
        formula = ""
    else:
        formula, data, style, total = calculated[field]
        role = "measure" if total else "dimension"
    kind = "quantitative" if role == "measure" else "ordinal" if data in ("date", "integer") else "nominal"
    extra = f" default-format={q(style)}" if style else ""
    caption = field if formula else field.replace("_", " ").capitalize()
    place = ' semantic-role="[Country].[ISO3166_2]"' if field == "country" else ""
    inside = f'<calculation class="tableau" formula={q(formula)}/>' if formula else ""
    return f'<column caption={q(caption)} datatype="{data}"{extra} name="{key(source, field)}" role="{role}"{place.replace("ISO3166_2", "Name")} type="{kind}">{inside}</column>'


def data_source(source: str) -> str:
    file, caption, columns, calculated = SOURCES[source]
    colors = ""
    if source == "sales":
        maps = "".join(f'<map to="{color}"><bucket>"{period}"</bucket></map>' for period, color in ((YEAR_1, LIGHT), (YEAR_2, DARK), (REST, ORANGE)))
        instance = pill(source, "name period")
        colors = f'{instance[1]}<style><style-rule element="mark"><encoding attr="color" field="[none:period:nk]" type="palette">{maps}</encoding></style-rule></style>'
    return (f'<datasource caption={q(caption)} inline="true" name="{source}" version="18.1"><connection class="federated"><named-connections>'
            f'<named-connection caption={q(caption)} name="hyper.{source}"><connection authentication="auth-none" author-locale="en_US" class="hyper" '
            f'dbname="Data/bi/{file[:-4]}.hyper" default-settings="yes" port="" sslmode="" username="tableau_internal_user"/></named-connection></named-connections>'
            f'<relation connection="hyper.{source}" name="Extract" table="[Extract].[Extract]" type="table"/></connection><aliases enabled="yes"/>'
            + "".join(column(source, field) for field in (*columns, *calculated)) + colors + "</datasource>")


def words(text: str, size: int = 9, color: str = "#333333", bold: bool = False) -> str:
    return f'<run{" bold=" + chr(34) + "true" + chr(34) if bold else ""} fontcolor="{color}" fontsize="{size}">{escape(text)}</run>'


def title(head: str, note: str = "") -> str:
    return f"<formatted-text>{words(head, 12, '#1a1a1a', True)}" + (f"<run>Æ&#10;</run>{words(note, 9, '#666666')}" if note else "") + "</formatted-text>"


def sheet(name: str, source: str, head: str, note: str = "", rows: str = "", cols: str = "", mark: str = "Bar", color: str = "", fixed: str = DARK, label: str = "",
          tip: tuple[str, ...] = (), filters: str = "", slices: tuple[str, ...] = (), sort: tuple[str, str] | None = None, formats: str = "", big: bool = False,
          axis_format: str = "", hide_axis: bool = False, uses: tuple[str, ...] = (), names: int = 0, small: bool = False) -> str:
    """One worksheet. Fields are given as for pill(); rows and cols may name two fields separated by ' + '."""
    fields = [field for shelf in (rows, cols) for field in shelf.split(" + ") if field] + [field for field in (color, label, *tip, *uses, *slices) if field]
    if sort:
        fields += list(sort)
    fields = list(dict.fromkeys(fields))
    needed: list[str] = []
    for field in fields:  # a calculated field also needs the columns in its formula
        plain = field.partition(" ")[2]
        for other in (*SOURCES[source][2], plain):
            if other == plain or (plain in SOURCES[source][3] and f"[{other}]" in SOURCES[source][3][plain][0]):
                needed.append(other)
    declared = "".join(column(source, field) for field in dict.fromkeys(needed)) + "".join(pill(source, field)[1] for field in fields)
    full = lambda field: pill(source, field)[0]
    shelf = lambda text: f"({' + '.join(full(field) for field in text.split(' + '))})" if " + " in text else full(text) if text else ""
    encodings = "".join(f'<{kind} column="{full(field)}"/>' for kind, field in (("color", color), ("text", label), *(("tooltip", field) for field in tip)) if field)
    label_style = ""
    if big:
        label_style = f'<customized-label><formatted-text><run bold="true" fontcolor="#1a1a1a" fontsize="20">&lt;{full(label)}&gt;</run></formatted-text></customized-label>'
    order = f'<computed-sort column="{full(sort[0])}" direction="DESC" using="{full(sort[1])}"/>' if sort else ""
    cut = f"<slices>{''.join(f'<column>{full(field)}</column>' for field in slices)}</slices>" if slices else ""
    styles = [f'<style-rule element="worksheet"><format attr="display-field-labels" scope="rows" value="false"/><format attr="display-field-labels" scope="cols" value="false"/></style-rule>']
    axes = ""
    for scope, text in (("rows", rows), ("cols", cols)):
        for field in (text.split(" + ") if text else ()):
            if field.startswith(("sum", "total", "month ")):
                measure = not field.startswith("month ")
                plain = field.partition(" ")[2]
                shown = plain if plain in SOURCES[source][3] else plain.replace("_", " ").capitalize()
                axes += f'<format attr="title" class="0" field="{full(field)}" scope="{scope}" value="{shown if measure and " + " in text else ""}"/>'
                if hide_axis and measure and " + " not in text:
                    axes += f'<format attr="display" class="0" field="{full(field)}" scope="{scope}" value="false"/>'
    if axes:
        styles.append(f'<style-rule element="axis">{axes}</style-rule>')
    if axis_format:
        field, style = axis_format.split("|")
        styles.append(f'<style-rule element="label"><format attr="text-format" field="{full(field)}" value={q(style)}/></style-rule>')
    if names:  # room for the names on the left, in pixels
        styles.append(f'<style-rule element="header"><format attr="width" field="{full(rows)}" value="{names}"/></style-rule>')
    shown = "true" if label else "false"
    tiny = '<style-rule element="datalabel"><format attr="font-size" value="7"/></style-rule>' if small else ""
    paint = "" if color else f'<format attr="mark-color" value="{fixed}"/>'
    return (f'<worksheet name={q(name)}><layout-options><title>{title(head, note)}</title></layout-options><table><view><datasources>'
            f'<datasource caption={q(SOURCES[source][1])} name="{source}"/></datasources><datasource-dependencies datasource="{source}">{declared}</datasource-dependencies>'
            f'{filters}{order}{cut}<aggregation value="true"/></view><style>{"".join(styles)}{formats}</style>'
            f'<panes><pane><view><breakdown value="auto"/></view><mark class="{mark}"/><encodings>{encodings}</encodings>{label_style}'
            f'<style><style-rule element="mark"><format attr="mark-labels-show" value="{shown}"/><format attr="mark-labels-cull" value="true"/>{paint}</style-rule>{tiny}</style></pane></panes>'
            f'<rows>{shelf(rows)}</rows><cols>{shelf(cols)}</cols></table><simple-id uuid="{{{uuid.uuid5(uuid.NAMESPACE_URL, name)}}}"/></worksheet>')


def keep(source: str, field: str, *members: str, group: int = 0) -> str:
    """A filter on names: all of them, or only some."""
    name = pill(source, field)[0]
    level = name.split("].", 1)[1]
    inside = (f'<groupfilter function="level-members" level="{level}" user:ui-enumeration="all" user:ui-marker="enumerate"/>' if not members else
              f'<groupfilter function="member" level="{level}" member={q(members[0])} user:ui-domain="database" user:ui-enumeration="inclusive" user:ui-marker="enumerate"/>')
    return f'<filter class="categorical" column="{name}"{f" filter-group={chr(34)}{group}{chr(34)}" if group else ""}>{inside}</filter>'


def between(source: str, field: str, low: str, high: str = "", group: int = 0) -> str:
    limits = f"<min>{low}</min>" + (f"<max>{high}</max>" if high else "")
    return (f'<filter class="quantitative" column="{pill(source, field)[0]}"{f" filter-group={chr(34)}{group}{chr(34)}" if group else ""} '
            f'included-values="in-range{"" if high else "-or-null"}">{limits}</filter>')


def top(source: str, field: str, formula: str, number: int) -> str:
    name = pill(source, field)[0]
    level = name.split("].", 1)[1]
    return (f'<filter class="categorical" column="{name}"><groupfilter count="{number}" end="top" function="end" units="records" user:ui-marker="end" user:ui-top-by-field="true">'
            f'<groupfilter direction="DESC" expression={q(formula)} function="order" user:ui-marker="order"><groupfilter function="level-members" level="{level}" '
            'user:ui-enumeration="all" user:ui-marker="enumerate"/></groupfilter></groupfilter></filter>')


def check_sheet(source: str) -> str:
    """The reference figures of one table, one below the other."""
    names = [pill(source, f"total {field}") for field in CHECKS[source]]
    members = "".join(f'<groupfilter function="member" level="[:Measure Names]" member={q(chr(34) + name + chr(34))}/>' for name, _ in names)
    order = "".join(f"<bucket>{escape(chr(34) + name + chr(34))}</bucket>" for name, _ in names)
    used = [field for field in SOURCES[source][2] if any(f"[{field}]" in SOURCES[source][3][name][0] for name in CHECKS[source])]
    declared = "".join(column(source, field) for field in (*used, *CHECKS[source])) + "".join(element for _, element in names)
    name = f"Check {source}"
    return (f'<worksheet name="{name}"><layout-options><title>{title("From " + SOURCES[source][0])}</title></layout-options><table><view><datasources>'
            f'<datasource caption={q(SOURCES[source][1])} name="{source}"/></datasources><datasource-dependencies datasource="{source}">{declared}</datasource-dependencies>'
            f'<filter class="categorical" column="[{source}].[:Measure Names]"><groupfilter function="union" user:op="manual">{members}</groupfilter></filter>'
            f'<manual-sort column="[{source}].[:Measure Names]" direction="ASC"><dictionary>{order}</dictionary></manual-sort>'
            f'<slices><column>[{source}].[:Measure Names]</column></slices><aggregation value="true"/></view>'
            f'<style><style-rule element="header"><format attr="width" field="[{source}].[:Measure Names]" value="260"/></style-rule></style>'
            f'<panes><pane><view><breakdown value="auto"/></view><mark class="Text"/><encodings><text column="[{source}].[Multiple Values]"/></encodings></pane></panes>'
            f'<rows>[{source}].[:Measure Names]</rows><cols/></table><simple-id uuid="{{{uuid.uuid5(uuid.NAMESPACE_URL, name)}}}"/></worksheet>')


def sheets() -> dict[str, str]:
    """All worksheets by name."""
    result: dict[str, str] = {}

    def add(name: str, source: str, head: str, **options) -> None:
        result[name] = sheet(name, source, head, **options)

    # Filters shared by the whole page. Tableau keeps the numbers 1 and 2 for itself, and loses a filter that uses them.
    both = keep("sales", "name country", group=3) + between("sales", "day date", "#2009-12-01#", "#2011-12-09#", group=4)
    cut = ("name country", "day date")
    for name, field in (("Gross sales", "sum gross_sales"), ("Returns", "sum returns"), ("Net sales", "sum net_sales"), ("Sales invoices", "sum sales_invoices"),
                        ("Average order value", "total Average order value")):
        note = {"Gross sales": "before returns", "Returns": "goods and cancelled orders", "Net sales": "gross sales + returns", "Sales invoices": "without cancellations",
                "Average order value": "gross sales ÷ invoices"}[name]
        add(f"KPI {name}", "sales", name, note=note, mark="Text", label=field, filters=both, slices=cut, big=True)
    add("Net sales by month", "sales", "Net sales by month", note="All countries together peak in November in both years. December 2011 is left out: it has only nine days.",
        rows="sum net_sales", cols="month Month on one axis", mark="Line", color="name period", tip=("sum gross_sales", "sum returns"),
        filters=both + keep("sales", "name complete_month", '"Yes"'), slices=(*cut, "name complete_month"), axis_format="month Month on one axis|*mmm")
    add("Active customers", "customers", "Customers who bought in each month", note="All countries; the filters do not change it. Never add the months up.",
        rows="sum active_customers", cols="month month", fixed=GREY, filters=keep("customers", "name complete_month", '"Yes"'), slices=("name complete_month",), axis_format="month month|*mmm yy")

    add("Net sales by country", "sales", "Net sales by country", note="Whole period. Click a country to filter the chart on the right.",
        rows="name country", cols="sum net_sales", label="sum net_sales", sort=("name country", "sum net_sales"), hide_axis=True, tip=("total Return value rate", "sum sales_invoices"),
        filters=keep("sales", "name Home or abroad", '"Other countries"'), slices=("name Home or abroad",))
    add("Country by month", "sales", "Net sales by month of the chosen country", note="All countries until you click one. Without December 2011.",
        rows="sum net_sales", cols="month date", mark="Line", filters=keep("sales", "name complete_month", '"Yes"'), slices=("name complete_month",), axis_format="month date|*mmm yy")
    add("Top products", "products", "Two bestsellers were almost only cancelled orders", note="The 10 products with the most units sold, whole period, all countries.",
        rows="name Product", cols="sum gross_units + sum net_units", label="", sort=("name Product", "sum gross_units"), filters=top("products", "name Product", "SUM([gross_units])", 10),
        slices=("name Product",), tip=("sum gross_sales", "sum returns"), names=320)
    add("Return rate by product", "products", "Products with the highest share of returns", note="Returns ÷ gross sales. The 10 highest, from gross sales of £10,000.",
        rows="name Product", cols="total Return value rate", label="total Return value rate", fixed=ORANGE, sort=("name Product", "total Return value rate"), hide_axis=True,
        filters=top("products", "name Product", "IF SUM([gross_sales]) >= 10000 THEN -SUM([returns]) / SUM([gross_sales]) ELSE -1 END", 10), slices=("name Product",),
        tip=("sum returns", "sum gross_sales"), names=320)

    add("KPI Known customers", "groups", "Known customers", note="with a purchase", mark="Text", label="total Known customers with a purchase", big=True)
    add("KPI Repeat purchase rate", "groups", "Repeat purchase rate", note="customers with two or more orders", mark="Text", label="total Repeat purchase rate", big=True)
    add("KPI Without customer ID", "customers", "Without customer ID", note="share of gross sales", mark="Text", label="total Share without customer ID", big=True)
    add("Customer groups", "groups", "A quarter of the customers bring in most of the sales", note="Share of known customers, and share of their net sales.",
        rows="name segment", cols="total Share of customers + total Share of net sales", label="", sort=("name segment", "sum net_sales"), tip=("sum customers", "sum net_sales"))
    add("Retention", "cohorts", "How many customers buy again", note="By month of the first purchase in the data and months since. December 2009 also has older customers.",
        rows="monthname cohort_month", cols="number months_since_first", mark="Square", color="total Retention", label="total Retention", tip=("sum cohort_size", "sum active_customers"),
        filters=keep("cohorts", "name Later month", "true"), slices=("name Later month",), axis_format="monthname cohort_month|*mmm yyyy", small=True)
    add("Missing IDs by month", "customers", "Share of gross sales without a customer ID", note="These sales are missing in all customer figures.",
        rows="total Share without customer ID", cols="month month", mark="Line", filters=keep("customers", "name complete_month", '"Yes"'), slices=("name complete_month",), axis_format="month month|*mmm yy")
    add("Lines of the source", "lines", "What happened to all 1,067,371 lines", note="Every line of the source is kept or explained.",
        rows="name used_for", cols="sum lines", label="sum lines", fixed=GREY, sort=("name used_for", "sum lines"), hide_axis=True, tip=("sum line_value",), names=215)
    for source in CHECKS:
        result[f"Check {source}"] = check_sheet(source)
    return result


class Page:
    """A dashboard of fixed size. Places are in pixels."""

    def __init__(self, name: str, head: str, width: int = 1230, height: int = 700) -> None:
        self.name, self.width, self.height, self.zones, self.used, self.number = name, width, height, [], [], 2
        self.text(0, 0, width, 40, words(head, 18, "#1a1a1a", True))

    def _zone(self, x: int, y: int, w: int, h: int, rest: str, inside: str = "") -> None:
        self.number += 1
        place = f'h="{round(h * 100000 / self.height)}" id="{self.number}" w="{round(w * 100000 / self.width)}" x="{round(x * 100000 / self.width)}" y="{round(y * 100000 / self.height)}"'
        self.zones.append(f'<zone {place} {rest}>{inside}<zone-style><format attr="border-color" value="#000000"/><format attr="border-style" value="none"/>'
                          '<format attr="border-width" value="0"/><format attr="margin" value="6"/></zone-style></zone>')

    def text(self, x: int, y: int, w: int, h: int, runs: str) -> None:
        self._zone(x, y, w, h, 'type-v2="text"', f"<formatted-text>{runs}</formatted-text>")

    def view(self, name: str, x: int, y: int, w: int, h: int) -> None:
        self.used.append(name)
        self._zone(x, y, w, h, f"name={q(name)}")

    def filter(self, name: str, source: str, field: str, x: int, y: int, w: int, h: int, mode: str = "") -> None:
        self._zone(x, y, w, h, f'{f"mode={chr(34)}{mode}{chr(34)} " if mode else ""}name={q(name)} param="{pill(source, field)[0]}" type-v2="filter"')

    def legend(self, name: str, source: str, field: str, x: int, y: int, w: int, h: int) -> None:
        self._zone(x, y, w, h, f'name={q(name)} pane-specification-id="0" param="{pill(source, field)[0]}" type-v2="color"')

    def xml(self) -> str:
        size = f'maxheight="{self.height}" maxwidth="{self.width}" minheight="{self.height}" minwidth="{self.width}"'
        return (f'<dashboard name={q(self.name)}><style/><size {size}/><zones><zone h="100000" id="2" type-v2="layout-basic" w="100000" x="0" y="0">{"".join(self.zones)}</zone></zones>'
                f'<simple-id uuid="{{{uuid.uuid5(uuid.NAMESPACE_URL, self.name)}}}"/></dashboard>')

    def window(self, first: bool) -> str:
        views = "".join(f'<viewpoint name={q(name)}><zoom type="{"fit-width" if name in ("Net sales by country",) else "entire-view"}"/></viewpoint>' for name in self.used)
        return f'<window class="dashboard"{" maximized=" + chr(34) + "true" + chr(34) if first else ""} name={q(self.name)}><viewpoints>{views}</viewpoints><active id="-1"/></window>'


def pages(reference: list[dict]) -> list[Page]:
    grey = "#666666"
    source = "Data: Online Retail II, Daqing Chen, UCI Machine Learning Repository, CC BY 4.0. Historical sales of one UK online shop, 1 December 2009 to 9 December 2011, in pounds."
    first = Page("Sales overview", "Retail sales overview")
    for i, name in enumerate(("Net sales", "Gross sales", "Returns", "Sales invoices", "Average order value")):
        first.view(f"KPI {name}", i * 198, 40, 198, 92)
    first.filter("Net sales by month", "sales", "name country", 990, 40, 240, 52, "checkdropdown")
    first.filter("Net sales by month", "sales", "day date", 990, 92, 240, 84)
    first.view("Net sales by month", 0, 132, 990, 310)
    first.legend("Net sales by month", "sales", "name period", 990, 176, 240, 76)
    first.text(990, 252, 240, 190, words("How to read it", 10, "#1a1a1a", True) + "<run>Æ&#10;</run>" + words(
        "Gross sales: products on normal invoices. Returns: returned goods and cancelled orders, as a negative value. Net sales: gross sales + returns. "
        "This is not profit: the data has no costs. The filters change everything here except the customers below.", 9, grey))
    first.view("Active customers", 0, 442, 1230, 218)
    first.text(0, 660, 1230, 40, words(source + " The top row includes the nine days of December 2011.", 8, grey))

    second = Page("Products and countries", "Products and countries")
    second.view("Net sales by country", 0, 40, 540, 300)
    second.filter("Net sales by country", "sales", "name Home or abroad", 540, 40, 170, 96)
    second.text(540, 136, 170, 204, words("The United Kingdom has 85% of net sales and hides the others, so it is left out at first. Growth in a small country can come from one customer.", 9, grey))
    second.view("Country by month", 710, 40, 520, 300)
    second.view("Top products", 0, 340, 680, 320)
    second.view("Return rate by product", 680, 340, 550, 320)
    second.text(0, 660, 1230, 40, words(source + " A click on a country does not change the products.", 8, grey))

    third = Page("Customers and data quality", "Customers and data quality")
    for i, name in enumerate(("Known customers", "Repeat purchase rate", "Without customer ID")):
        third.view(f"KPI {name}", i * 220, 40, 220, 92)
    third.text(660, 40, 570, 92, words("Only sales with a customer ID can be counted here. Groups come from the days since the last order, the number of orders and net sales.", 9, grey))
    third.view("Customer groups", 0, 132, 490, 250)
    third.view("Retention", 490, 132, 740, 370)
    third.view("Missing IDs by month", 0, 382, 490, 278)
    third.view("Lines of the source", 490, 502, 740, 158)
    third.text(0, 660, 1230, 40, words(source, 8, grey))

    fourth = Page("Checks", "Comparison with the database")
    y = 40
    for name, height in (("sales", 250), ("products", 105), ("customers", 85), ("groups", 105)):
        fourth.view(f"Check {name}", 0, y, 560, height)
        y += height
    fourth.text(0, y, 560, 700 - y, words("Left: calculated by Tableau. Right: calculated in PostgreSQL from single invoice lines.", 9, grey))
    lines = words("PostgreSQL", 12, "#1a1a1a", True)
    for source_name in CHECKS:
        for figure in CHECKS[source_name]:
            number = next(row["value"] for row in reference if row["figure"] == figure)
            lines += f"<run>Æ&#10;</run>{words(f'{figure}:  {float(number):,.2f}' if '.' in number else f'{figure}:  {int(number):,}', 10)}"
    fourth.text(560, 40, 670, 660, lines)
    return [first, second, third, fourth]


def workbook(reference: list[dict]) -> str:
    views, boards = sheets(), pages(reference)
    action = ('<actions><action caption="Show the chosen country" name="[Action1]"><activation auto-clear="true" type="on-select"/>'
              '<source dashboard="Products and countries" type="sheet" worksheet="Net sales by country"/><command command="tsc:tsl-filter">'
              '<param name="exclude" value="Net sales by country,Top products,Return rate by product"/><param name="special-fields" value="all"/><param name="target" value="Products and countries"/></command></action></actions>')
    hidden = "".join(f'<window class="worksheet" hidden="true" name={q(name)}><cards><edge name="left"><strip size="160"><card type="pages"/><card type="filters"/><card type="marks"/></strip></edge>'
                     '<edge name="top"><strip size="2147483647"><card type="columns"/></strip><strip size="2147483647"><card type="rows"/></strip><strip size="31"><card type="title"/></strip></edge></cards></window>'
                     for name in views)
    return ("<?xml version='1.0' encoding='utf-8' ?>\n"
            '<workbook source-build="2026.3.3" source-platform="mac" version="18.1" xmlns:user="http://www.tableausoftware.com/xml/user">'
            '<document-format-change-manifest><SheetIdentifierTracking/><SortTagCleanup/><WindowsPersistSimpleIdentifiers/></document-format-change-manifest><preferences/>'
            f'<datasources>{"".join(data_source(name) for name in SOURCES)}</datasources>{action}<worksheets>{"".join(views.values())}</worksheets>'
            f'<dashboards>{"".join(board.xml() for board in boards)}</dashboards><windows>{"".join(board.window(i == 0) for i, board in enumerate(boards))}{hidden}</windows></workbook>')


def extracts(folder: Path) -> dict[str, bytes]:
    """The tables as Tableau extracts. Tableau Public opens nothing else."""
    from tableauhyperapi import Connection, CreateMode, HyperProcess, Inserter, NULLABLE, SqlType, TableDefinition, TableName, Telemetry

    kinds = {"date": (SqlType.date(), date.fromisoformat), "string": (SqlType.text(), str), "integer": (SqlType.big_int(), int), "real": (SqlType.double(), float)}
    result = {}
    with tempfile.TemporaryDirectory() as place, HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hyper:
        for file, _, columns, _ in SOURCES.values():
            path = Path(place) / f"{file[:-4]}.hyper"
            with (folder / file).open(encoding="utf-8", newline="") as opened:
                rows = [[kinds[columns[name][0]][1](text) for name, text in row.items()] for row in csv.DictReader(opened)]
            with Connection(hyper.endpoint, path, CreateMode.CREATE_AND_REPLACE) as connection:
                connection.catalog.create_schema("Extract")
                table = TableDefinition(TableName("Extract", "Extract"), [TableDefinition.Column(name, kinds[kind][0], NULLABLE) for name, (kind, _, _) in columns.items()])
                connection.catalog.create_table(table)
                with Inserter(connection, table) as inserter:
                    inserter.add_rows(rows)
                    inserter.execute()
            result[path.name] = path.read_bytes()
    return result


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.build_dashboard", description=__doc__.split("\n")[0])
    parser.add_argument("--input", type=Path, default=ROOT / "artifacts/bi")
    parser.add_argument("--output", type=Path, default=ROOT / f"artifacts/bi/{NAME}.twbx")
    parser.add_argument("--replace", action="store_true", help="replace an existing file, and lose what was changed in it")
    options = parser.parse_args(arguments)
    if options.output.exists() and not options.replace:
        print(f"{options.output} exists already, so nothing was written. Use --replace to start again.", file=sys.stderr)
        return 1
    with (options.input / "reference.csv").open(encoding="utf-8", newline="") as file:
        reference = list(csv.DictReader(file))
    with zipfile.ZipFile(options.output, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(f"{NAME}.twb", workbook(reference))
        for name, content in extracts(options.input).items():
            target.writestr(f"Data/bi/{name}", content)
    print(f"Wrote {options.output}. Open it in Tableau to check it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
