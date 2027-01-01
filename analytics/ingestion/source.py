"""Read every line of the original workbook without changing or dropping any."""

from __future__ import annotations

import hashlib
import io
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

HEADERS = ("Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country")
COLUMNS = ["sheet_id", "source_row", "invoice", "stock_code", "description", "quantity", "invoiced_at",
           "price", "customer_id", "country"]
SHEETS = 2


class SourceError(Exception):
    """The file does not have the expected form. Nothing is loaded."""


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_workbook(path: Path) -> pd.DataFrame:
    """One row per line of both sheets, with its sheet (1 or 2) and its row number in Excel.

    Prices become ``price_milli``, whole thousandths of a pound, so that sums are exact.
    """
    with ProcessPoolExecutor(SHEETS) as pool:  # one process per sheet
        parts = list(pool.map(_read_sheet, [path] * SHEETS, range(SHEETS)))
    lines = pd.DataFrame([row for part in parts for row in part], columns=COLUMNS)
    if lines.empty:
        raise SourceError("The workbook has no lines.")
    return _typed(lines)


def _open(path: Path) -> io.BytesIO | Path:
    if path.suffix != ".zip":
        return path
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.endswith(".xlsx")]
        if len(names) != 1:
            raise SourceError(f"{path.name} must contain exactly one .xlsx file.")
        return io.BytesIO(archive.read(names[0]))


def _read_sheet(path: Path, index: int) -> list[tuple]:
    book = openpyxl.load_workbook(_open(path), read_only=True, data_only=True)
    if len(book.worksheets) != SHEETS:
        raise SourceError(f"Expected {SHEETS} sheets, found {len(book.worksheets)}.")
    rows = book.worksheets[index].iter_rows(values_only=True)
    header = next(rows, ())
    if tuple(header) != HEADERS:
        raise SourceError(f"Sheet {index + 1} has unexpected columns: {header}")
    return [(index + 1, number, *row) for number, row in enumerate(rows, start=2)]


def _typed(lines: pd.DataFrame) -> pd.DataFrame:
    """Fixed types for all columns. A value that does not fit stops the run and names its place."""
    def stop_if(bad: pd.Series, what: str) -> None:
        if bad.any():
            first = lines[bad].iloc[0]
            raise SourceError(f"{bad.sum():,} lines have {what}, first in sheet {first.sheet_id}, "
                              f"row {first.source_row}.")

    for name in ("invoice", "stock_code", "quantity", "invoiced_at", "price", "country"):
        stop_if(lines[name].isna(), f"no value for {name}")
    for name in ("invoice", "stock_code", "description", "country"):
        # Excel keeps codes such as 85048 as numbers. Spaces and letter case stay as they are.
        lines[name] = lines[name].map(lambda value: None if value is None else str(value)).astype("string")

    for name in ("quantity", "price", "customer_id"):
        number = pd.to_numeric(lines[name], errors="coerce")
        stop_if((number.isna() & lines[name].notna()) | np.isinf(number), f"no valid number for {name}")
        lines[name] = number
    for name in ("quantity", "customer_id"):
        stop_if(lines[name].notna() & (lines[name] % 1 != 0), f"a {name} that is not a whole number")
    lines["quantity"] = lines["quantity"].astype("int64")
    lines["customer_id"] = lines["customer_id"].astype("Int64").astype("string")

    when = pd.to_datetime(lines["invoiced_at"], errors="coerce")
    stop_if(when.isna(), "no valid date")
    lines["invoiced_at"] = when.dt.round("s")

    milli = (lines["price"] * 1000).round()
    stop_if((lines["price"] * 1000 - milli).abs() > 1e-4, "a price with more than three decimals")
    lines["price_milli"] = milli.astype("int64")
    return lines.drop(columns="price")
