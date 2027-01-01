"""Shared parts of the notebooks: read the warehouse, draw in one style, save charts and figures."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import FuncFormatter

from analytics.ingestion.load import connect

OUTPUT = Path(__file__).resolve().parents[1] / "artifacts" / "analysis"
BLUE, ORANGE, GREY, TEXT, MUTED, LINES = "#257de0", "#f47230", "#b8b8b8", "#191919", "#666666", "#e4e4e4"
RED = "#ec4647"
# Light to dark, for values that only differ in size.
BLUES = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
# The first two full years of the data. December 2011 has only nine days.
YEARS = {"Dec 2009 – Nov 2010": ("2009-12-01", "2010-12-01"), "Dec 2010 – Nov 2011": ("2010-12-01", "2011-12-01")}


def setup() -> None:
    plt.rcParams.update({
        "figure.figsize": (8, 4.2), "figure.dpi": 110, "savefig.dpi": 160, "figure.constrained_layout.use": True,
        "font.family": ["Arial", "DejaVu Sans"], "font.size": 10, "text.color": TEXT, "axes.labelcolor": MUTED,
        "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlepad": 12,
        "xtick.color": MUTED, "ytick.color": MUTED, "xtick.major.size": 0, "ytick.major.size": 0,
        "axes.edgecolor": LINES, "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": LINES, "grid.linewidth": 0.8, "axes.axisbelow": True,
        "lines.linewidth": 2, "lines.solid_capstyle": "round", "legend.frameon": False})


def query(sql: str) -> pd.DataFrame:
    """Read from the finished tables as the user who cannot write."""
    with connect(reader=True) as conn:
        cursor = conn.execute(sql)
        table = pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])
    for name in table:
        if table[name].map(lambda value: isinstance(value, Decimal)).any():
            table[name] = table[name].astype(float)
    return table


def in_thousands(value: float, _place: int = 0) -> str:
    return f"{'−' if value < 0 else ''}£{abs(value) / 1000:,.0f}K" if value else "0"


THOUSANDS = FuncFormatter(in_thousands)


def save(figure: plt.Figure, name: str) -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT / f"{name}.png", facecolor="white", metadata={"Software": None})


def record(part: str, **figures: float | int | str) -> None:
    """Keep the figures that the case study quotes, so that a test can compare them."""
    path = OUTPUT / "figures.json"
    OUTPUT.mkdir(parents=True, exist_ok=True)
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    known[part] = figures
    path.write_text(json.dumps(dict(sorted(known.items())), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
