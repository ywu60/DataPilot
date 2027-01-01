"""Usage: python -m analytics.ingestion [--source FILE] [--output FOLDER] [--load]"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from analytics.ingestion.classify import classify
from analytics.ingestion.load import LoadError, connect, load
from analytics.ingestion.quality import as_markdown, check, summarize
from analytics.ingestion.source import SourceError, checksum, read_workbook

ROOT = Path(__file__).resolve().parents[2]


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.ingestion", description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / ".cache/online-retail/online_retail_ii.zip",
                        help="the workbook, as .xlsx or inside a .zip")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/data-quality", help="folder for the summary")
    parser.add_argument("--load", action="store_true", help="also load all lines into PostgreSQL")
    options = parser.parse_args(arguments)
    if not options.source.is_file():
        print(f"{options.source} is missing. scripts/get_online_retail.py downloads it.", file=sys.stderr)
        return 2

    started, steps = time.monotonic(), {}

    def done(step: str) -> None:
        steps[step] = round(time.monotonic() - started - sum(steps.values()), 1)
        print(f"{step}: {steps[step]} s")

    try:
        sha256 = checksum(options.source)
        lines = read_workbook(options.source)
        done("read")
        lines = classify(lines)
        checks = check(lines, sha256)
        summary = summarize(lines, sha256, checks)
        done("check")
        options.output.mkdir(parents=True, exist_ok=True)
        text = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
        (options.output / "summary.json").write_text(text, encoding="utf-8")
        (options.output / "summary.md").write_text(as_markdown(summary), encoding="utf-8")
        failed = [item for item in checks if not item["passed"]]
        for item in failed:
            print(f"FAILED: {item['check']} ({item['broken']:,})", file=sys.stderr)
        if failed:
            print("Nothing was loaded.", file=sys.stderr)
            return 1
        if options.load:
            with connect() as conn:
                load(conn, lines, summary["source"])
            done("load")
    except (SourceError, LoadError, psycopg.Error) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1

    log = ROOT / "runs" / "ingestion.jsonl"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"finished": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sha256": sha256,
                               "lines": len(lines), "loaded": options.load, "seconds": steps}) + "\n")
    print(f"{len(lines):,} lines, {len(checks)} of {len(checks)} checks passed. Summary: {options.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
