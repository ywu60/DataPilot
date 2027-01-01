"""Run the analyses in analytics/sql as the read-only user and save their results.

Usage: python -m analytics.run_sql [--output FOLDER]
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

import psycopg

from analytics.ingestion.load import LoadError, connect

QUERIES = Path(__file__).resolve().parent / "sql"
ROOT = QUERIES.parents[1]
SHOWN = 16  # rows in the overview; the CSV files have all


def describe(path: Path) -> tuple[str, str]:
    """The question and the techniques from the first two lines of a query."""
    found = re.match(r"-- Question: (.+)\n-- Techniques: (.+)\n", path.read_text(encoding="utf-8"))
    if not found:
        raise ValueError(f"{path.name} must start with its question and its techniques.")
    return found[1], found[2]


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.run_sql", description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/sql")
    output = parser.parse_args(arguments).output
    output.mkdir(parents=True, exist_ok=True)
    text = ["# Results of the SQL analyses", "Written by `python -m analytics.run_sql`. Do not edit by hand.", "",
            "Money is in pounds and without charges such as postage. The queries are in `analytics/sql/`. "
            "[The metric catalog](../../docs/METRIC_CATALOG.md) explains the figures.", ""]
    try:
        with connect(reader=True) as conn:
            for path in sorted(QUERIES.glob("*.sql")):
                question, techniques = describe(path)
                cursor = conn.execute(path.read_text(encoding="utf-8"))
                names, rows = [column.name for column in cursor.description], cursor.fetchall()
                with (output / f"{path.stem}.csv").open("w", encoding="utf-8", newline="") as file:
                    csv.writer(file).writerows([names, *rows])
                shown = [["" if value is None else str(value) for value in row] for row in rows[:SHOWN]]
                text += [f"## {path.stem[:2]}. {question}", f"`{path.name}`. SQL: {techniques}.", "",
                         f"| {' | '.join(names)} |", "|" + "---|" * len(names),
                         *(f"| {' | '.join(row)} |" for row in shown), ""]
                if len(rows) > SHOWN:
                    text += [f"{SHOWN} of {len(rows)} rows. All are in `{path.stem}.csv`.", ""]
                print(f"{path.stem}: {len(rows)} rows")
    except (LoadError, psycopg.Error, ValueError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    (output / "README.md").write_text("\n".join(text), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
