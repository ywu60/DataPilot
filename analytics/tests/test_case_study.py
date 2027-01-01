"""The case study quotes the figures of the notebooks, and the notebooks are complete."""

from __future__ import annotations

import json
import re
from pathlib import Path

import nbformat
import pytest

ROOT = Path(__file__).resolve().parents[2]
CASE_STUDY = ROOT / "docs" / "CASE_STUDY.md"
# Figures that the page leaves out.
NOT_QUOTED = {"known_customers", "best_tenth_pct", "within_hour_value_pct", "within_hour_lines_pct",
              "unmatched_lines_pct", "two_largest"}


def figures():
    return json.loads((ROOT / "artifacts/analysis/figures.json").read_text(encoding="utf-8"))


def test_all_figures_are_quoted_correctly():
    text = CASE_STUDY.read_text(encoding="utf-8")
    for part, values in figures().items():
        for name, value in values.items():
            if name in NOT_QUOTED:
                continue
            number = re.escape(f"{abs(value):,}")
            pattern = rf"(?<![\d.,]){number}%" if name.endswith("_pct") else rf"(?<![\d.,]){number}(?![\d%]|[.,]\d)"
            assert re.search(pattern, text), f"{part}: {name} = {value} is not in the case study"


def test_links_lead_to_files():
    for link in re.findall(r"\]\((\.\./[^)#]+)", CASE_STUDY.read_text(encoding="utf-8")):
        assert (CASE_STUDY.parent / link).resolve().is_file(), link


@pytest.mark.parametrize("path", sorted((ROOT / "analytics/notebooks").glob("*.ipynb")), ids=lambda path: path.stem)
def test_notebooks_ran_from_the_beginning(path):
    notebook = nbformat.read(path, as_version=4)
    nbformat.validate(notebook)
    cells = [cell for cell in notebook.cells if cell.cell_type == "code"]
    assert [cell.execution_count for cell in cells] == list(range(1, len(cells) + 1))
    for cell in cells:
        for output in cell.outputs:
            assert output.output_type != "error" and output.get("name") != "stderr"
            # No customer IDs in published results.
            assert not re.search(r"\b1[2-8]\d{3}\b(?![.,]\d)", str(output.get("data", {}).get("text/plain", "")))
