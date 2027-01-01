"""Make every result again, from the raw workbook to the page "Insights".

Usage: python -m analytics.pipeline [--from STEP]

It needs the packages in requirements.lock, the database of infra/setup.sh and the workbook that
scripts/get_online_retail.py downloads. It stops at the first step that fails. Each step can also run alone,
as python -m analytics.STEP. The AI test and the measurement of the indexes are not part of it. Neither are the finished
Excel and Tableau files: docs/BI_GUIDE.md has their steps, and the page "Insights" says if they are out of date.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEPS = (
    ("ingestion", "--load"),  # check every line and load it
    ("warehouse", "build"),  # build and test the tables
    ("run_sql",),
    ("reconcile",),  # compare SQL with a separate calculation
    ("export_bi",),
    ("build_workbook",),
    ("forecast", "--test"),
    ("run_notebooks",),
    ("export_insights",),
)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.pipeline", description=__doc__.split("\n")[0])
    parser.add_argument("--from", dest="first", choices=[step[0] for step in STEPS], default=STEPS[0][0], help="start at this step")
    first = [step[0] for step in STEPS].index(parser.parse_args(arguments).first)
    started = time.monotonic()
    for number, (name, *options) in enumerate(STEPS[first:], first + 1):
        print(f"\n[{number}/{len(STEPS)}] {name}", flush=True)
        clock = time.monotonic()
        code = subprocess.run([sys.executable, "-m", f"analytics.{name}", *options], cwd=ROOT).returncode
        if code:
            print(f"Stopped: {name} failed. Later steps did not run, so their results are old.", file=sys.stderr)
            return code
        print(f"{name}: {time.monotonic() - clock:.0f} s", flush=True)
    print(f"\nAll steps are done, in {time.monotonic() - started:.0f} s.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
