"""The page "Insights": results of the portfolio part, shown without a model.

It reads one file, ``artifacts/insights.json``, which ``analytics/export_insights.py`` makes. Nothing is calculated
from a question, and no database is opened. The file counts as untrusted: text is escaped, figures must be numbers,
and a file that does not fit is not shown at all. If a result has changed since, the page says so.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Sequence

from datapilot.report import _bar_path, escape

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = "artifacts/insights.json"
MAX_BYTES = 1_000_000
# The only files that the page offers: address, place, type, name and description. Nothing in a request chooses a path.
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILES = {
    "retail_report_final.xlsx": ("artifacts/excel/retail_report_final.xlsx", _XLSX, "Excel report", "Formulas, pivot tables, a pivot chart and a slicer"),
    "DataPilot_Retail_Analytics.twbx": ("artifacts/bi/DataPilot_Retail_Analytics.twbx", "application/octet-stream", "Tableau workbook", "Three dashboards, with their data"),
    "case_study.txt": ("docs/CASE_STUDY.md", "text/plain; charset=utf-8", "Case study", "Findings, recommendations and limits"),
    "excel-pivot-sales.png": ("docs/images/excel-pivot-sales.png", "image/png", "", "Excel: net sales by country and period"),
    "excel-pivot-customers.png": ("docs/images/excel-pivot-customers.png", "image/png", "", "Excel: customer groups"),
    "tableau-overview.png": ("docs/images/tableau-overview.png", "image/png", "", "Tableau: sales overview"),
    "tableau-products.png": ("docs/images/tableau-products.png", "image/png", "", "Tableau: products and countries"),
    "tableau-customers.png": ("docs/images/tableau-customers.png", "image/png", "", "Tableau: customers and data quality"),
}
MAX_FILE_BYTES = 10_000_000
# Written by analytics/record_reports.py after a check: the checksums of each report, its tables and its pictures.
RECORD = "artifacts/reports.json"
REPORTS = {"retail_report_final.xlsx": ("excel-pivot-sales.png", "excel-pivot-customers.png"),
           "DataPilot_Retail_Analytics.twbx": ("tableau-overview.png", "tableau-products.png", "tableau-customers.png")}
_COMMAND = "<pre>.venv/bin/python -m analytics.export_insights</pre>"


def file(name: str, root: Path = ROOT) -> tuple[bytes, str] | None:
    """The bytes and type of an offered file, or nothing."""
    if name not in FILES:
        return None
    place, kind, *_ = FILES[name]
    try:
        with (root / place).open("rb") as opened:
            raw = opened.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    return (raw, kind) if len(raw) <= MAX_FILE_BYTES else None


def content(root: Path = ROOT) -> str:
    """The main part of the page, or an explanation why there is none."""
    try:
        with (root / SNAPSHOT).open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
    except OSError:
        return _notice("There are no results to show yet", "Create them from the files in <code>artifacts/</code>:")
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError("too large")
        data = json.loads(raw)
        if data["version"] != 2:
            raise ValueError("unknown version")
        body = _page(data, root)
        changed = sorted(name for name, checksum in data["inputs"].items() if _checksum(root, name) != checksum)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ZeroDivisionError, OverflowError, RecursionError):
        return _notice("The results cannot be shown", "The file <code>artifacts/insights.json</code> is damaged or from another version. Create it again:")
    if changed:
        names = ", ".join(f"<code>{escape(name)}</code>" for name in changed)
        body = _notice("These results are out of date", f"Changed or missing since they were collected: {names}. Update the page:") + body
    return body


def report_states(root: Path = ROOT) -> dict[str, tuple[str, str]]:
    """For each report and picture: "current", "stale", "changed" or "unchecked", and a sentence about it.

    Equal checksums only show that nothing has changed since the last check. They do not show that a figure is right.
    """
    try:
        with (root / RECORD).open("rb") as opened:
            raw = opened.read(MAX_BYTES + 1)
        reports = json.loads(raw)["reports"] if len(raw) <= MAX_BYTES else {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        reports = {}
    states = {}
    for name, pictures in REPORTS.items():
        try:
            entry = reports[name]
            day, inputs, saved = str(entry["checked_on"]), dict(entry["inputs"]), dict(entry["pictures"])
            if not inputs:
                raise ValueError("no tables")
            changed = sorted(place for place, checksum in inputs.items() if _checksum(root, place) != checksum)
            if _checksum(root, FILES[name][0]) != entry["sha256"]:
                state = "changed", f"This file was changed after the check on {day}. Check it again"
            elif changed:
                state = "stale", f"Its tables changed after the check on {day}: {', '.join(changed)}"
            else:
                state = "current", f"The same file and tables as at the check on {day}"
            for picture in pictures:
                same = hashlib.sha256((file(picture, root) or (b"", ""))[0]).hexdigest() == saved.get(picture)
                states[picture] = state if state[0] != "current" or same else ("changed", "This picture was changed after the check")
        except (ValueError, KeyError, TypeError, AttributeError):
            state = "unchecked", "There is no valid record of a check"
            states.update(dict.fromkeys(pictures, state))
        states[name] = state
    return states


def _checksum(root: Path, name: str) -> str:
    path = (root / name).resolve()
    if not path.is_relative_to((root / "artifacts").resolve()):
        raise ValueError("a file outside the results")
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _notice(title: str, text: str) -> str:
    return f'<section class="card notice"><h2>{title}</h2><p>{text}</p>{_COMMAND}</section>'


# Numbers. Each of these fails for anything that is not a number.

def _pounds(value: float) -> str:
    return f"{'−' if value < 0 else ''}£{abs(value):,.0f}"


def _short(value: float) -> str:
    return f"£{value / 1e6:.2f}M" if abs(value) >= 1e6 else f"£{value / 1e3:,.0f}K"


def _count(value: float) -> str:
    return f"{value:,.0f}"


def _percent(value: float) -> str:
    return f"{value:.1f}%"


# Charts

def _scale(largest: float) -> tuple[float, float]:
    """A round distance between two to five grid lines, and the top of the scale."""
    power = 10 ** math.floor(math.log10(largest))
    unit = next(step * power for step in (0.25, 0.5, 1, 2) if largest / (step * power) <= 5)
    return unit, unit * math.ceil(largest / unit)


def _lines(name: str, labels: Sequence[str], series: Sequence[tuple[str, str, Sequence[float]]], form: Any, every: int) -> str:
    """Lines over equal steps, from zero. ``series`` has (name, style, values); the last value of each is labelled."""
    result = []
    for compact in (False, True):
        width, height, left, right, top, bottom = (340, 230, 58, 4, 12, 26) if compact else (820, 260, 66, 8, 12, 28)
        unit, high = _scale(max(value for _, _, values in series for value in values))
        slot = (width - left - right) / len(labels)
        x = lambda i: left + slot * (i + 0.5)
        y = lambda value: top + (height - top - bottom) * (1 - value / high)
        parts = [f'<svg class="line{" compact" if compact else ""}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(name)}">']
        for level in (unit * k for k in range(1, round(high / unit) + 1)):
            parts.append(f'<line class="grid" x1="{left}" x2="{width - right}" y1="{y(level):.1f}" y2="{y(level):.1f}"/>'
                         f'<text class="label" x="{left - 8}" y="{y(level):.1f}" text-anchor="end">{escape(form(level))}</text>')
        parts.append(f'<line class="axis" x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
        for _, style, values in series:
            path = "".join(f"{'L' if i else 'M'}{x(i):.1f} {y(value):.1f}" for i, value in enumerate(values))
            parts.append(f'<path class="series {style}" d="{path}"/>')
        step = every * 3 if compact else every
        for i, label in enumerate(labels):
            shown = "; ".join(f"{escape(title)} {escape(form(values[i]))}" for title, _, values in series if i < len(values))
            parts.append(f'<g><title>{escape(label)}: {shown}</title><rect class="hit" x="{x(i) - slot / 2:.1f}" y="{top}" '
                         f'width="{slot:.1f}" height="{height - top - bottom}"/>')
            if len(labels) <= 30:
                parts += [f'<circle class="point {style}" cx="{x(i):.1f}" cy="{y(values[i]):.1f}" r="4"/>'
                          for _, style, values in series if i < len(values)]
            if i % step == 0:
                place, anchor = (left, "start") if i == 0 and len(label) > 4 else (x(i), "middle")
                parts.append(f'<text class="label" x="{place:.1f}" y="{height - 9}" text-anchor="{anchor}">{escape(label)}</text>')
            parts.append("</g>")
        result.append("".join(parts) + "</svg>")
    return "".join(result) + _legend([(title, style) for title, style, _ in series])


def _bars(name: str, rows: Sequence[tuple[str, Sequence[float]]], titles: Sequence[tuple[str, str]], form: Any) -> str:
    """Horizontal bars from zero, one or two for each name."""
    result = []
    high = max(value for _, values in rows for value in values)
    for compact in (False, True):
        width, label_width, value_width = (340, 128, 76) if compact else (820, 260, 80)
        thick, room = 14, 16 * len(titles) + 14
        plot = width - label_width - value_width
        parts = [f'<svg class="{"compact" if compact else ""}" viewBox="0 0 {width} {room * len(rows)}" role="img" aria-label="{escape(name)}">']
        for i, (label, values) in enumerate(rows):
            shown = "; ".join(f"{escape(title)} {escape(form(value))}" for (title, _), value in zip(titles, values, strict=True))
            limit = 13 if compact else 28
            parts.append(f'<g><title>{escape(label)}: {shown}</title><rect class="hit" x="0" y="{i * room}" width="{width}" height="{room}"/>'
                         f'<text x="0" y="{i * room + room / 2}">{escape(label if len(label) <= limit else label[:limit - 1] + "…")}</text>')
            for k, ((_, style), value) in enumerate(zip(titles, values)):
                top, length = i * room + 7 + k * 16, plot * max(value, 0) / high
                if length:
                    parts.append(f'<path class="{style}" d="{_bar_path(label_width, top, length, thick, False)}"/>')
                parts.append(f'<text class="value" x="{label_width + length + 6:.1f}" y="{top + thick / 2}">{escape(form(value))}</text>')
            parts.append("</g>")
        parts.append(f'<line class="axis" x1="{label_width}" x2="{label_width}" y1="0" y2="{room * len(rows)}"/></svg>')
        result.append("".join(parts))
    return "".join(result) + _legend(titles)


def _legend(titles: Sequence[tuple[str, str]]) -> str:
    if len(titles) < 2:
        return ""
    return '<p class="legend">' + "".join(f'<span><i class="{style}"></i>{escape(title)}</span>' for title, style in titles) + "</p>"


def _table(heads: Sequence[str], rows: Sequence[Sequence[str]], text_columns: int = 1) -> str:
    """Cells must be escaped already, or be made by the functions for numbers."""
    css = lambda i: "" if i < text_columns else ' class="number"'
    head = "".join(f'<th scope="col"{css(i)}>{title}</th>' for i, title in enumerate(heads))
    body = "".join("<tr>" + "".join(f"<td{css(i)}>{cell}</td>" for i, cell in enumerate(row)) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _data(heads: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    return f"<details><summary>Show the figures</summary>{_table(heads, rows)}</details>"


def _evidence(*files: str) -> str:
    return f'<p class="muted">Evidence: {", ".join(f"<code>{file}</code>" for file in files)}</p>'


def _card(key: str, title: str, *parts: str) -> str:
    return f'<section class="card" id="{key}"><h2>{title}</h2>{"".join(parts)}</section>'


# The page

_SECTIONS = (("overview", "Overview"), ("countries", "Countries"), ("products", "Products"), ("customers", "Customers"), ("forecast", "Forecast"),
             ("how", "Data and checks"), ("files", "Excel and Tableau"), ("assistant", "AI assistant"))


def _page(data: dict[str, Any], root: Path) -> str:
    links = "".join(f'<a href="#{key}">{name}</a>' for key, name in _SECTIONS)
    return f'<nav class="sections" aria-label="Parts of this page">{links}</nav>' + "".join((
        _overview(data), _countries(data), _products(data), _customers(data), _forecast(data), _how(data), _files(root), _ai(data)))


def _bridge(steps: Sequence[tuple[str, float]], form: Any) -> str:
    """From a first value over a loss to what is left, as horizontal bars. A minus is hatched by its color and named by its label."""
    (first, high), (second, lost), (third, left) = steps
    if not 0 <= left <= high or abs(high + lost - left) > 1:
        raise ValueError("the steps do not add up")
    result = []
    for compact in (False, True):
        width, label_width, value_width, room = (340, 88, 104, 40) if compact else (820, 180, 100, 38)
        plot = width - label_width - value_width
        parts = [f'<svg class="{"compact" if compact else ""}" viewBox="0 0 {width} {3 * room}" role="img" aria-label="From gross to net sales">']
        for i, (name, value, start, style) in enumerate(((first, high, 0, "other"), (second, lost, left, "loss"), (third, left, 0, "up"))):
            x, length, y = label_width + plot * start / high, max(plot * abs(value) / high, 1), i * room
            parts.append(f'<g><title>{name}: {escape(form(value))}</title><text x="0" y="{y + room / 2}">{name}</text>'
                         f'<rect class="{style}" x="{x:.1f}" y="{y + 9}" width="{length:.1f}" height="{room - 18}"/>'
                         f'<text class="value" x="{x + length + 6:.1f}" y="{y + room / 2}">{escape(form(value))}</text></g>')
        parts.append(f'<line class="axis" x1="{label_width}" x2="{label_width}" y1="0" y2="{3 * room}"/></svg>')
        result.append("".join(parts))
    return "".join(result)


def _overview(data: dict[str, Any]) -> str:
    ref, sales, source, returns = data["reference"], data["sales"], data["source"], data["returns"]
    gross, back, net = (ref[f"{name}, whole period"] for name in ("Gross sales", "Returns", "Net sales"))
    tiles = [("Net sales", _short(net), "after returns"), ("Returns", _percent(-100 * back / gross), "of gross sales"),
             ("Sales invoices", _count(ref["Sales invoices, whole period"]), "without cancellations"),
             ("Known customers", _count(ref["Known customers with a purchase"]), "with a purchase")]
    months = [(str(name), value) for name, value in data["months"]]
    full = months[:-1]  # the data ends after nine days of the last month
    return _card(
        "overview", "What two years of sales show",
        f'<p>Product sales of a UK online retailer, {escape(source["first"])} to {escape(source["last"])}, in pounds. Real and public, '
        "but historical data. This project takes the raw workbook to a tested PostgreSQL warehouse, an analysis, a forecast, an Excel report and an "
        "AI assistant. This page shows saved results and uses no language model.</p>",
        '<dl class="tiles">' + "".join(f"<div><dt>{name}</dt><dd>{value}</dd><dd class=\"muted\">{note}</dd></div>" for name, value, note in tiles) + "</dl>",
        "<h3>Sales peaked in both Novembers</h3>",
        _lines("Net sales by month", [name for name, _ in full], [("Net sales", "", [value for _, value in full])], _short, 3),
        f'<p class="muted">Net sales by month. {escape(months[-1][0])} is left out of the chart, because the data has only its first nine days.</p>',
        _data(("Month", "Net sales"), [(escape(name), _pounds(value)) for name, value in months]),
        "<h3>From gross to net sales</h3>",
        _bridge([("Gross sales", gross), ("Returns", back), ("Net sales", net)], _pounds),
        '<p class="muted">Gross sales are products on normal invoices. Returns include cancelled orders. Postage and fees are left out.</p>',
        f'<p>Net sales grew by {_percent(sales["net_change_pct"])} in the second year. Known customers spent {_pounds(-sales["known"])} '
        f'less: the growth comes from sales without a customer ID. Two cancelled orders make up {_count(returns["two_largest_pct"])}% of all returns.</p>',
        _evidence("docs/CASE_STUDY.md", "analytics/notebooks/01_sales.ipynb", "analytics/sql/03_gross_to_net.sql"))


def _countries(data: dict[str, Any]) -> str:
    sales, rows = data["sales"], [(str(name), (value,)) for name, value in data["countries"]]
    return _card(
        "countries", "Growth abroad can mean one customer",
        _bars("Net sales by country", rows, [("Net sales", "up")], _short),
        '<p class="muted">Net sales, whole period, the eight largest countries after the United Kingdom.</p>',
        f'<p>Australia grew by {_pounds(sales["australia_change"])}. One customer made {_count(sales["australia_largest_pct"])}% of its sales in '
        f'the second year, and {_count(sales["netherlands_largest_pct"])}% in the Netherlands. Treat these as single accounts, not as markets.</p>',
        _evidence("analytics/sql/07_growth_by_country.sql"))


def _products(data: dict[str, Any]) -> str:
    rows = [(str(name), (sold, left)) for name, sold, left in data["products"]]
    return _card(
        "products", "Two of the ten bestsellers were cancelled orders",
        _bars("Units of the ten products with the most units sold", rows, [("Units sold", "other"), ("Units after returns", "up")], _count),
        "<p>A paper craft and a storage jar are among the ten products with the most units sold. Each comes from one huge order that was cancelled "
        "within minutes. Rank products after returns.</p>",
        _evidence("analytics/notebooks/03_returns.ipynb", "analytics/sql/05_misleading_top_sellers.sql"))


def _customers(data: dict[str, Any]) -> str:
    customers, rows = data["customers"], data["retention"]
    shares = [value for _, value in rows]
    return _card(
        "customers", f"In a given later month, {min(shares):.0f}% to {max(shares):.0f}% of new customers buy again",
        _lines("New customers who bought again, by months after the first purchase", [str(month) for month, _ in rows],
               [("Bought again", "", [value for _, value in rows])], _percent, 1),
        '<p class="muted">Share of new customers with a purchase, by months after the first one. Each point uses the customers that the data covers '
        "that long. Customers of December 2009 are left out, because they may not be new.</p>",
        f'<p>{_count(customers["loyal_customers_pct"])}% of the known customers bring in {_count(customers["loyal_sales_pct"])}% of their net sales. '
        f'{_count(customers["lapsing_customers"])} good customers have stopped ordering and are worth a call.</p>',
        _data(("Months after the first purchase", "Bought again"), [(_count(month), _percent(value)) for month, value in rows]),
        _evidence("analytics/notebooks/02_customers.ipynb", "analytics/sql/10_cohort_retention.sql"))


def _forecast(data: dict[str, Any]) -> str:
    forecast = data["forecast"]
    weeks, chosen = forecast["weeks"], forecast["chosen"]
    errors = {name: error for name, error, _ in forecast["errors"]}
    better = 100 * (1 - errors[chosen] / errors["Last week"])
    return _card(
        "forecast", "Last year’s week is a good sales forecast",
        _lines("Weekly gross sales, actual and forecast", [str(week) for week, _, _ in weeks],
               [("Actual", "other", [value for _, value, _ in weeks]), ("Forecast, four weeks before", "", [value for _, _, value in weeks])], _short, 2),
        f'<p class="muted">Held-out test: weekly gross sales. The method was chosen on earlier weeks only. Test weeks start from {escape(forecast["from"])} '
        f'to {escape(forecast["to"])}; the chart has those that were predicted four weeks before.</p>',
        _table(("Method", "Average error", "Share of sales"), [
            (f"<strong>{escape(name)} (chosen)</strong>" if name == chosen else escape(name), _pounds(error), _percent(share))
            for name, error, share in forecast["errors"]]),
        f'<p>The chosen method is {better:.0f}% better than repeating the last known week. The more complex methods were not clearly better than it.</p>'
        f'<p>The range that should hold 80% of the forecasts held {_count(forecast["band_inside_pct"])}%. This is one autumn only, so plan with a margin.</p>',
        _evidence("analytics/notebooks/04_forecast.ipynb", "artifacts/forecast/summary.json"))


def _ai(data: dict[str, Any]) -> str:
    agent, direct, same = data["ai"]["agent"], data["ai"]["direct"], data["ai_same_questions"]

    def share(group: dict[str, Any]) -> str:
        low, high = group["interval_95"]
        return f'{_count(group["right"])} of {_count(group["cases"])} <span class="muted">({100 * low:.0f}–{100 * high:.0f}%)</span>'

    return _card(
        "assistant", "How well the AI assistant answers new questions",
        f'<p>{_count(agent["cases"])} new questions were written with their correct answers before the model saw them, and asked once. The model runs on this '
        "computer. It only plans: fixed code calculates every figure.</p>",
        _table(("Result, several steps", "Right (95% range)"), [
            ("Questions with an answer", share(agent["answerable"])),
            ("Questions that must not be answered", share(agent["declined"]))]),
        _table(("Kind of question", "Right", "Questions"), [
            (escape(name), _count(group["right"]), _count(group["cases"])) for name, group in agent["by_type"].items()]),
        _table(("What went wrong, and what did not", "Count"), [
            ("Answers with wrong values", f'{_count(agent["answers_with_wrong_values"])} of {_count(agent["answers"])}'),
            ("Answers to questions that should have none", _count(agent["answers_that_should_not_exist"])),
            ("Needless questions back", _count(agent["needless_questions"])),
            ("Refused, although there is an answer", _count(agent["refused_although_answerable"])),
            ("Figures without evidence", _count(agent["figures_without_evidence"]))]),
        f'<p>Of the questions that must not be answered, {_count(agent["how_declined"].get("refused", 0))} were refused, and for '
        f'{_count(agent["how_declined"].get("clarify", 0))} the assistant asked a question back. That is safe, but a clear “no” would be better.</p>',
        f'<p>Several steps help: of the same {_count(direct["cases"])} single questions, {_count(same["agent"])} were right with several steps and '
        f'{_count(same["direct"])} with one query.</p>',
        f'<p class="muted">Half of the replies took up to {agent["seconds_p50"]:.0f} seconds, and 95% up to {agent["seconds_p95"]:.0f}, '
        f'on a busy computer. The questions were written by the developers, '
        f'not by users. Model: {escape(agent["planner"])}.</p>',
        '<p>The <a href="/">assistant</a> answers questions about gross sales before returns. It does not use the warehouse, and it makes no forecasts.</p>',
        _evidence("eval/benchmark_cases.json", "artifacts/ai-benchmark/agent.json"))


_STATUS = {"overlap_copy": "In both sheets of the workbook", "accounting_adjustment": "Bad debt", "cancellation": "Returned or cancelled",
           "stock_adjustment": "Stock correction", "zero_price": "Given away", "sale": "Sale", "unclassified": "Not classified",
           "other_adjustment": "Other correction"}


def _how(data: dict[str, Any]) -> str:
    rows = [(escape(_STATUS.get(name, name)), escape(meaning), _count(lines)) for name, lines, meaning in data["quality"]]
    steps = ("Excel workbook with the raw data", "Python: load every line and give it one status", "PostgreSQL and dbt: a star schema with tests",
             "SQL, notebooks, forecast: analysis", "Excel, Tableau and this page: the results")
    source = data["source"]
    return _card(
        "how", "How the figures are made",
        '<ol class="flow">' + "".join(f"<li>{step}</li>" for step in steps) + "</ol>",
        f'<p>All {_count(data["raw_lines"])} lines of the workbook are accounted for:</p>',
        _table(("Status", "Meaning", "Lines"), rows, 2),
        "<h3>How it was checked</h3>",
        _table(("Check", "Result"), [
            ("Rules for the loaded data", f'{_count(data["checks"]["rules_passed"])} of {_count(data["checks"]["rules"])} passed'),
            ("Values compared with a separate calculation", f'{_count(data["checks"]["compared"])}, {_count(data["checks"]["different"])} different'),
            ("Lines without a status", _count(data["raw_lines"] - sum(lines for _, lines, _ in data["quality"])))]),
        "<h3>What indexes changed</h3>",
        _table(("Query", "Without indexes", "With indexes"), [(escape(name), f"{before:.1f} ms", f"{after:.1f} ms") for name, before, after in data["speed"]]),
        '<p class="muted">Median of 15 runs on one computer. A query that reads the whole table gains nothing.</p>',
        _evidence("artifacts/data-quality/summary.md", "artifacts/reconciliation/summary.json", "artifacts/sql/benchmark.md"),
        "<h3>Limits</h3><ul><li>Historical data of one shop. No costs, so nothing about profit.</li>"
        "<li>Sales without a customer ID are missing in all customer figures.</li>"
        "<li>Comparisons show where something changed, not why.</li></ul>",
        "<p>To make everything again, see <code>docs/WAREHOUSE_SCHEMA.md</code>. Test results are in <code>docs/RESULTS.md</code>.</p>",
        f'<p class="muted">Data: {escape(source["title"])}, {escape(source["author"])}, {escape(source["doi"])}, CC BY 4.0. '
        f'Collected on {escape(data["made_on"])}.</p>')


def _files(root: Path) -> str:
    """Finished files to download, and pictures of them. What does not exist is named as missing."""
    there = {name: (root / place).is_file() for name, (place, *_) in FILES.items()}
    words = {"current": "Current", "stale": "Out of date", "changed": "Changed", "unchecked": "Not checked"}
    states = report_states(root)

    def state(name: str) -> str:
        if name not in states or not there[name]:
            return ""
        kind, text = states[name]
        return f'<span class="state {kind}">{words[kind]}</span> <span class="muted">{escape(text)}.</span>'

    rows = [(title, about, state(name), f'<a href="/files/{name}"{"" if name.endswith(".txt") else " download"}>{"Open" if name.endswith(".txt") else "Download"}</a>' if there[name] else "Not finished yet")
            for name, (_, _, title, about) in FILES.items() if title]
    pictures = "".join(f'<figure><a href="/files/{name}"><img src="/files/{name}" alt="{about}" loading="lazy"></a><figcaption>{about}'
                       f'{"" if states[name][0] == "current" else f" ({words[states[name][0]].lower()})"}</figcaption></figure>'
                       for name, (_, kind, _, about) in FILES.items() if kind == "image/png" and there[name])
    return _card("files", "The reports in Excel and Tableau",
                 "<p>Both use the same tables from the warehouse. Each finished file compares its figures with the database on its page “Checks”.</p>",
                 _table(("File", "Content", "State", ""), rows, 4),
                 '<p class="muted">“Current” means that nothing has changed since the last check. It does not prove that the figures are right.</p>',
                 f'<div class="pictures">{pictures}</div>' if pictures else "", _evidence("docs/BI_GUIDE.md"))
