"""Measure three queries with and without the indexes of the fact table.

Usage: python -m analytics.benchmark [--output FOLDER]

The indexes are removed inside a transaction that is undone at the end, so the warehouse stays as
it was. Every query runs once to fill the memory, then RUNS times. The median is reported.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

import psycopg

from analytics.ingestion.load import LoadError, connect

ROOT = Path(__file__).resolve().parents[1]
TABLE, RUNS = "mart.fct_transaction_line", 15
QUERIES = {
    "One product by month": f"""
        SELECT date_trunc('month', invoice_date), sum(line_value) FROM {TABLE}
        WHERE stock_code = '85123A' AND (is_gross_sale OR is_return) GROUP BY 1 ORDER BY 1""",
    "One day, by country": f"""
        SELECT country, sum(line_value), count(DISTINCT invoice) FROM {TABLE}
        WHERE invoice_date = '2011-11-10' AND is_gross_sale GROUP BY 1 ORDER BY 1""",
    "All products, whole period": f"""
        SELECT stock_code, sum(line_value) FROM {TABLE} WHERE is_gross_sale GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10""",
}


def measure(conn: psycopg.Connection, query: str) -> dict:
    rows = conn.execute(query).fetchall()
    times, plan = [], {}
    for _ in range(RUNS):
        plan = conn.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query}").fetchone()[0][0]
        times.append(plan["Execution Time"])
    top = plan["Plan"]
    return {"rows": rows, "median": statistics.median(times), "low": min(times), "high": max(times),
            "pages": top["Shared Hit Blocks"] + top["Shared Read Blocks"], "scan": _scan(top)}


def _scan(node: dict) -> str:
    """How the plan reads the table."""
    if "Scan" in node["Node Type"] and node["Node Type"] != "Bitmap Index Scan":
        return ("Parallel " if node.get("Parallel Aware") else "") + node["Node Type"]
    return next((found for child in node.get("Plans", ()) if (found := _scan(child))), "")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.benchmark", description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/sql")
    output = parser.parse_args(arguments).output
    try:
        with connect() as conn:
            version = conn.execute("SHOW server_version").fetchone()[0]
            lines = conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]
            after = {name: measure(conn, query) for name, query in QUERIES.items()}
            for (index,) in conn.execute("""SELECT indexrelid::regclass::text FROM pg_index
                                            WHERE indrelid = %s::regclass AND NOT indisprimary""", (TABLE,)).fetchall():
                conn.execute(f"DROP INDEX {index}")
            before = {name: measure(conn, query) for name, query in QUERIES.items()}
            conn.rollback()
    except (LoadError, psycopg.Error) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    if any(before[name]["rows"] != after[name]["rows"] for name in QUERIES):
        print("The results differ with and without indexes.", file=sys.stderr)
        return 1
    text = ["# Effect of the indexes", "Written by `python -m analytics.benchmark`. Do not edit by hand.", "",
            f"PostgreSQL {version}, {lines:,} lines in `{TABLE}`, {RUNS} runs each after one to fill the memory. "
            "Times are the median, with the fastest and slowest run. Both versions returned the same rows.", "",
            "| Query | Without indexes | With indexes | Pages read | How the table was read |", "|---|---:|---:|---:|---|"]
    for name in QUERIES:
        old, new = before[name], after[name]
        text.append(f"| {name} | {old['median']:.1f} ms ({old['low']:.1f}–{old['high']:.1f}) | {new['median']:.1f} ms "
                    f"({new['low']:.1f}–{new['high']:.1f}) | {old['pages']:,} → {new['pages']:,} | {old['scan']} → {new['scan']} |")
    text += ["", "The queries are in `analytics/benchmark.py`. Times on another computer will differ.", ""]
    output.mkdir(parents=True, exist_ok=True)
    (output / "benchmark.md").write_text("\n".join(text), encoding="utf-8")
    print("\n".join(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
