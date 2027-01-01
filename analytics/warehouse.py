"""Build and test the warehouse with dbt, using the settings in infra/.env.

Usage: python -m analytics.warehouse [dbt arguments]     Without arguments: build
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from analytics.ingestion.load import settings

PROJECT = Path(__file__).resolve().parent / "dbt"
LOGS = PROJECT.parents[1] / "runs" / "dbt"


def dbt(*arguments: str, **extra: str) -> subprocess.CompletedProcess[str]:
    """Run dbt. ``extra`` replaces single settings, for example POSTGRES_DB."""
    environment = {**os.environ, **settings(), **extra, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    command = [str(Path(sys.executable).with_name("dbt")), *arguments,
               "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT)]
    environment.setdefault("DBT_LOG_PATH", str(LOGS))
    environment.setdefault("DBT_TARGET_PATH", str(LOGS / "target"))
    return subprocess.run(command, env=environment, text=True)


if __name__ == "__main__":
    sys.exit(dbt(*(sys.argv[1:] or ["build"])).returncode)
