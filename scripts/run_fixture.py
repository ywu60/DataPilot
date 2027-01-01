#!/usr/bin/env python3
"""Build the retail fixture, run every reference case and save the results.

Usage: python3 scripts/run_fixture.py

Writes runs/fixture/reference_results.json and schema_manifest.json.
Exits 0 if every case matches its expected answer, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.data.fixture import build_fixture, schema_manifest  # noqa: E402
from datapilot.data.reference import build_report  # noqa: E402

OUTPUT_DIR = ROOT / "runs" / "fixture"


def write_json(path: Path, content: dict[str, Any]) -> None:
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def run(output_dir: Path) -> int:
    with closing(build_fixture()) as conn:
        manifest = schema_manifest(conn)
        report = build_report(conn)

    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "schema_manifest.json", manifest)
    write_json(output_dir / "reference_results.json", report)

    for case in report["cases"]:
        print(f"{'PASS' if case['passed'] else 'FAIL'}  {case['case_id']}  {case['question']}")
        if not case["passed"]:
            print(f"      expected {case['expected']}\n      actual   {case['actual']}")
    summary = report["summary"]
    print(f"{summary['passed']}/{summary['total']} cases passed; results in {output_dir}")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    # No options: argparse supplies --help and rejects stray arguments.
    argparse.ArgumentParser(
        description="Run the reference cases and write runs/fixture/."
    ).parse_args()
    sys.exit(run(OUTPUT_DIR))
