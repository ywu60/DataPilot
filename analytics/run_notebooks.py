"""Run all notebooks from the beginning and save them with their results.

Usage: python -m analytics.run_notebooks
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import nbformat
from jupyter_client.manager import AsyncKernelManager
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ROOT / "analytics" / "notebooks"


def run(path: Path) -> str:
    """An empty text, or the error that stopped the notebook. A failed notebook is not saved."""
    notebook = nbformat.read(path, as_version=4)
    try:
        with tempfile.TemporaryDirectory() as folder:
            # "ipc" uses local files instead of network ports. They belong in a temporary folder, not in the project.
            kernel = AsyncKernelManager(kernel_name="python3", transport="ipc", ip=f"{folder}/k")
            NotebookClient(notebook, km=kernel, timeout=300, record_timing=False, resources={"metadata": {"path": str(ROOT)}}).execute()
    except CellExecutionError as error:
        return str(error)
    notebook.metadata.pop("widgets", None)
    nbformat.write(notebook, path)
    return ""


def main() -> int:
    paths = sorted(NOTEBOOKS.glob("*.ipynb"))
    failed = False
    for path in paths:  # one after the other, because they share artifacts/analysis/figures.json
        error = run(path)
        failed |= bool(error)
        print(f"{path.name}: {'FAILED' if error else 'done'}")
        if error:
            print(error, file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
