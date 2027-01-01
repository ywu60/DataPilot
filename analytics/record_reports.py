"""Record that the finished Excel and Tableau reports were checked, for the state shown on the page "Insights".

Usage: python -m analytics.record_reports [--opened-and-checked]

Without the option it only shows the state. With it, it first runs analytics/tests/test_bi_files.py, and writes the
checksums of both reports, their tables and their pictures to artifacts/reports.json only if every test passes.
Use the option only after you opened, clicked through, saved and opened both files again, as docs/BI_GUIDE.md describes.
The record shows that nothing has changed since then. It cannot show that a figure is right.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

from analytics.build_dashboard import SOURCES

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot import insights  # noqa: E402

TABLES = {  # what each report contains or is compared with
    "retail_report_final.xlsx": ("sales_daily.csv", "customers_monthly.csv", "products_monthly.csv", "customer_groups.csv", "reference.csv"),
    "DataPilot_Retail_Analytics.twbx": (*(source[0] for source in SOURCES.values()), "reference.csv"),
}


def record(root: Path = ROOT) -> dict:
    """The checksums of everything that belongs to a report. Fails if a file is missing."""
    def checksum(place: str) -> str:
        return hashlib.sha256((root / place).read_bytes()).hexdigest()

    return {"version": 1, "reports": {name: {
        "checked_on": date.today().isoformat(), "sha256": checksum(insights.FILES[name][0]),
        "inputs": {f"artifacts/bi/{table}": checksum(f"artifacts/bi/{table}") for table in TABLES[name]},
        "pictures": {picture: checksum(insights.FILES[picture][0]) for picture in pictures},
    } for name, pictures in insights.REPORTS.items()}}


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.record_reports", description=__doc__.split("\n")[0])
    parser.add_argument("--opened-and-checked", action="store_true", help="test both files and record them as checked")
    if parser.parse_args(arguments).opened_and_checked:
        if subprocess.run([sys.executable, "-m", "pytest", "-q", "analytics/tests/test_bi_files.py"], cwd=ROOT).returncode:
            print("Stopped: a test failed, so nothing was recorded.", file=sys.stderr)
            return 1
        try:
            content = record()
        except OSError as error:
            print(f"Stopped: {error}", file=sys.stderr)
            return 1
        (ROOT / insights.RECORD).write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8")
    states = insights.report_states(ROOT)
    for name, (state, text) in states.items():
        print(f"{state:10} {name}: {text}.")
    return 0 if all(state == "current" for state, _ in states.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
