"""Where DataPilot keeps what you import and, for the web page, your earlier answers."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    """``.datapilot`` in the current folder, or the folder named by DATAPILOT_HOME."""
    return Path(os.environ.get("DATAPILOT_HOME") or ".datapilot").absolute()


def private_folder(path: Path) -> Path:
    """Create a folder that only this user can open."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path
