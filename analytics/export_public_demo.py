"""Make the read-only dashboard in docs/demo from the saved results.

Usage: python -m analytics.export_public_demo

The design is in analytics/demo/, and every figure comes from artifacts/ or docs/FINAL_RESULTS.md. The page needs no
server, database or model: open docs/demo/index.html. It only reads sums, never single customers. It stops if the
Insights results or the finished Excel and Tableau files are out of date (see docs/BI_GUIDE.md), and the same results
always give the same files.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot import insights  # noqa: E402

DESIGN = ROOT / "analytics/demo"
OUTPUT = ROOT / "docs/demo"
PICTURES = ("tableau-overview.png", "tableau-products.png", "tableau-customers.png", "excel-pivot-sales.png")
WORDS = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve")


def _rows(name: str) -> list[dict[str, str]]:
    with (ROOT / "artifacts/bi" / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _json(name: str) -> Any:
    return json.loads((ROOT / "artifacts" / name).read_text(encoding="utf-8"))


def _pounds(value: float | Decimal) -> str:
    return f"£{value:,.0f}"


def _day(value: str) -> str:
    day = date.fromisoformat(value[:10])
    return f"{day.day} {day:%B %Y}"


def _check_state(results: dict[str, Any]) -> None:
    """Old results must not be shown as checked ones."""
    old = [name for name, checksum in results["inputs"].items() if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != checksum]
    if old:
        raise ValueError(f"artifacts/insights.json is out of date: {', '.join(old)}. Run analytics.export_insights")
    for name, (state, text) in insights.report_states(ROOT).items():
        if state != "current":
            raise ValueError(f"{name} is not checked: {text}. See docs/BI_GUIDE.md")


def data(results: dict[str, Any]) -> dict[str, Any]:
    """The tables behind the charts. Each keeps its own level of detail; they are never joined."""
    products: dict[str, list[Any]] = {}
    for row in _rows("products_monthly.csv"):
        entry = products.setdefault(row["stock_code"], [row["description"], 0, 0, Decimal()])
        entry[1] += int(row["gross_units"])
        entry[2] += int(row["net_units"])
        entry[3] += Decimal(row["net_sales"])
    groups: dict[str, list[Any]] = defaultdict(lambda: [0, Decimal()])
    for row in _rows("customer_groups.csv"):
        groups[row["segment"]][0] += int(row["customers"])
        groups[row["segment"]][1] += Decimal(row["net_sales"])
    answers = [[case["id"], turn["say"], turn["answer"]] for case in _json("ai-benchmark/agent.json")["cases"]
               if case["dataset"] == "online-retail" and case["right"] and len(case["turns"]) == 1
               for turn in case["turns"] if turn["outcome"] == "answered" and turn["answer"]]
    return {
        "sales": [[row["date"], row["country"], float(row["gross_sales"]), float(row["returns"]), float(row["net_sales"]),
                   int(row["sales_invoices"]), int(row["complete_month"] == "Yes")] for row in _rows("sales_daily.csv")],
        "products": [[code, *entry[:3], float(entry[3])] for code, entry in sorted(products.items())],
        "segments": [[name, customers, float(sales)] for name, (customers, sales) in sorted(groups.items())],
        "customers": [[row["month"], int(row["active_customers"])] for row in _rows("customers_monthly.csv")],
        "retention": results["retention"], "forecast": results["forecast"], "ai": answers,
        "sources": {"made_on": results["made_on"], "sha256": {**results["inputs"], **{
            f"artifacts/bi/{name}": hashlib.sha256((ROOT / "artifacts/bi" / name).read_bytes()).hexdigest()
            for name in ("customer_groups.csv", "customers_monthly.csv")}}},
    }


def figures(results: dict[str, Any]) -> dict[str, str]:
    """The text for each {{name}} in the design."""
    reference, sales, customers = results["reference"], results["sales"], results["customers"]
    gross, returned, net = (reference[f"{name}, whole period"] for name in ("Gross sales", "Returns", "Net sales"))
    buyers, repeat = (reference[name] for name in ("Known customers with a purchase", "Customers with two or more orders"))
    checks, forecast, ai = results["checks"], results["forecast"], results["ai"]["agent"]
    if checks["different"] or checks["rules_passed"] != checks["rules"]:
        raise ValueError("the saved checks have differences, and the page says that there are none")
    errors = {name: error for name, error, _ in forecast["errors"]}
    months = _rows("customers_monthly.csv")
    no_id = sum(Decimal(row["gross_sales_without_customer_id"]) for row in months) / sum(Decimal(row["gross_sales"]) for row in months)
    report = (ROOT / "docs/FINAL_RESULTS.md").read_text(encoding="utf-8")
    app, dbt = re.search(r"^\| App, [^|]*\| (\d+) of (\d+)", report, re.M), re.search(r"(\d+) data tests", report)
    if not app or not dbt:
        raise ValueError("docs/FINAL_RESULTS.md has no test results")
    answerable, declined = ai["answerable"], ai["declined"]
    models = [path.name.split("_")[0] for path in (ROOT / "analytics/dbt/models/marts").glob("*.sql")]
    checked = {entry["checked_on"] for entry in _json("reports.json")["reports"].values()}
    weeks = (date.fromisoformat(forecast["to"]) - date.fromisoformat(forecast["from"])).days // 7 + 1
    return {
        "net": f"£{net / 1e6:.2f}M", "gross": f"£{gross / 1e6:.2f}M", "invoices": f"{reference['Sales invoices, whole period']:,.0f}",
        "order_value": f"£{gross / reference['Sales invoices, whole period']:,.2f}", "return_rate": f"{-100 * returned / gross:.2f}%",
        "growth": f"{sales['net_change_pct']}", "known_less": _pounds(-sales["known"]), "growth_value": _pounds(
            reference["Net sales, Dec 2010 - Nov 2011"] - reference["Net sales, Dec 2009 - Nov 2010"]),
        "loyal_sales": f"{customers['loyal_sales_pct']}", "loyal_customers": f"{customers['loyal_customers_pct']}",
        "lapsing": f"{customers['lapsing_customers']:,}", "customers": f"{buyers:,.0f}", "repeat": f"{repeat:,.0f}",
        "repeat_rate": f"{100 * repeat / buyers:.2f}%", "no_id": f"{100 * no_id:.0f}", "two_largest": f"{results['returns']['two_largest_pct']}",
        "better": f"{100 * (1 - errors[forecast['chosen']] / errors['Last week']):.0f}", "methods": f"{len(errors)}", "weeks": f"{weeks}",
        "chosen_error": _pounds(errors[forecast["chosen"]]), "last_week_error": _pounds(errors["Last week"]),
        "ridge_error": _pounds(next(error for name, error in errors.items() if name.startswith("Ridge"))),
        "displayed": WORDS[len(forecast["weeks"])],
        "lines": f"{results['raw_lines']:,}", "rules": f"{checks['rules_passed']}/{checks['rules']}", "rule_count": f"{checks['rules']}",
        "compared": f"{checks['compared']:,}", "bi": f"{len(reference)}/{len(reference)}",  # the check of the workbooks needs all of them
        "dimensions": f"{models.count('dim')}", "facts": f"{models.count('fct')}", "marts": f"{models.count('mart')}", "dbt_tests": dbt[1],
        "sql": f"{len(list((ROOT / 'analytics/sql').glob('*.sql')))}", "app_tests": f"{app[1]}/{app[2]}",
        "questions": f"{ai['cases']}", "right": f"{answerable['right']}/{answerable['cases']}", "right_pct": f"{100 * answerable['right'] / answerable['cases']:.0f}",
        "answerable": f"{answerable['cases']}", "wrong": f"{answerable['cases'] - answerable['right']}", "declined": f"{declined['right']}/{declined['cases']}",
        "refused": f"{ai['how_declined']['refused']}", "clarified": f"{ai['how_declined']['clarify']}", "seconds": f"{ai['seconds_p50']:.0f}",
        "asked_on": _day(ai["started"]), "made_on": _day(results["made_on"]), "checked_on": " and ".join(_day(day) for day in sorted(checked)),
    }


def build() -> dict[str, bytes]:
    """Every file of the page, by its name."""
    results = _json("insights.json")
    _check_state(results)
    tables = data(results)
    texts = figures(results)
    design = (DESIGN / "index.html").read_text(encoding="utf-8")
    unused = set(texts) - set(re.findall(r"\{\{(\w+)\}\}", design))
    if unused:
        raise ValueError(f"the design does not use {', '.join(sorted(unused))}")
    page = re.sub(r"\{\{(\w+)\}\}", lambda match: html.escape(texts[match[1]]), design)
    # A product name must not be able to end the script.
    content = json.dumps(tables, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    files = {"index.html": page.encode(), "data.js": f"window.DATAPILOT={content};\n".encode()}
    for name in ("app.js", "style.css"):
        files[name] = (DESIGN / name).read_bytes()
    for path in sorted([*(DESIGN / "fonts").glob("*.ttf"), DESIGN / "fonts/OFL.txt"]):
        files[f"fonts/{path.name}"] = path.read_bytes()
    for name in PICTURES:
        files[f"images/{name}"] = (ROOT / insights.FILES[name][0]).read_bytes()
    for name in insights.REPORTS:
        files[f"files/{name}"] = (ROOT / insights.FILES[name][0]).read_bytes()
    return files


def main() -> int:
    try:
        files = build()
    except (OSError, KeyError, IndexError, ValueError) as error:
        print(f"Stopped, and docs/demo was not changed: {error}", file=sys.stderr)
        return 1
    others = {path.relative_to(OUTPUT).as_posix() for path in OUTPUT.rglob("*") if path.is_file() and path.name != ".DS_Store"} - set(files)
    if others:  # everything in this folder may be published one day
        print(f"Stopped: docs/demo has files that do not belong to the page: {', '.join(sorted(others))}", file=sys.stderr)
        return 1
    for name, content in files.items():
        (OUTPUT / name).parent.mkdir(parents=True, exist_ok=True)
        (OUTPUT / name).write_bytes(content)
    print(f"Wrote {len(files)} files, {sum(map(len, files.values())) / 1e6:.1f} MB. Open {OUTPUT / 'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
