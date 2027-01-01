#!/usr/bin/env python3
"""Download real sales of a UK online retailer, and import them as the dataset "online-retail".

Usage: python3 scripts/get_online_retail.py

The data is "Online Retail II" by Daqing Chen, from the UCI Machine Learning Repository
(https://doi.org/10.24432/C5CG6D), under CC BY 4.0. It has every invoice from December 2009 to
9 December 2011. The download has 46 MB, and everything takes about a minute and a half.

The workbook is turned into a CSV file with two changes, and the script says how many lines each
one concerns. Its two sheets both contain 1 to 9 December 2010, so those days are taken from the
second sheet only. Lines with a price of zero are corrections of the stock and not sales.
"""

from __future__ import annotations

import csv
import hashlib
import io
import sys
import urllib.request
import xml.etree.ElementTree as ElementTree
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.importing import import_csv  # noqa: E402

SOURCE = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
SHA256 = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
FOLDER = ROOT / ".cache" / "online-retail"
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_OVERLAP = datetime(2010, 12, 1)
_HEADERS = ("Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country")


def download(target: Path) -> None:
    if not target.exists():
        print(f"Downloading {SOURCE}")
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        with urllib.request.urlopen(SOURCE, timeout=60) as reply, part.open("wb") as file:
            while block := reply.read(1 << 20):
                file.write(block)
        part.replace(target)
    with target.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != SHA256:
            sys.exit(f"{target} is not the file that this script was written for. Delete it and try again.")


def sheet(book: zipfile.ZipFile, name: str, texts: list[str]) -> Iterator[list[str]]:
    """The rows of one sheet, as text. Cells that are left out are empty."""
    with book.open(name) as file:
        rows = ElementTree.iterparse(file, events=("start", "end"))
        _, root = next(rows)
        for event, element in rows:
            if event != "end" or element.tag != f"{_X}row":
                continue
            cells = [""] * len(_HEADERS)
            for cell in element:
                value = cell.find(f"{_X}v")
                place = ord(cell.get("r")[0]) - ord("A")
                if value is not None and place < len(cells):
                    cells[place] = texts[int(value.text)] if cell.get("t") == "s" else value.text
            yield cells
            element.clear()
            root.clear()


def convert(archive: Path, target: Path) -> None:
    repeated = zero = written = 0
    with zipfile.ZipFile(archive) as outer, outer.open("online_retail_II.xlsx") as inner:
        book = zipfile.ZipFile(io.BytesIO(inner.read()))
    strings = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
    texts = ["".join(part.text or "" for part in item.iter(f"{_X}t")) for item in strings]
    with target.open("w", encoding="utf-8", newline="") as file:
        out = csv.writer(file)
        out.writerow(_HEADERS)
        for number in (1, 2):
            rows = sheet(book, f"xl/worksheets/sheet{number}.xml", texts)
            if tuple(next(rows)) != _HEADERS:
                sys.exit("The columns of the workbook are not the expected ones.")
            for row in rows:
                # Excel counts days from 1899-12-30.
                when = datetime(1899, 12, 30) + timedelta(seconds=round(float(row[4]) * 86400))
                if number == 1 and when >= _OVERLAP:
                    repeated += 1
                elif float(row[5]) == 0:
                    zero += 1
                else:
                    row[4] = when.isoformat(" ")
                    row[5] = repr(float(row[5]))
                    out.writerow(row)
                    written += 1
    print(f"Wrote {written:,} lines to {target}. Left out: {repeated:,} lines that are in both sheets, and "
          f"{zero:,} stock corrections with a price of zero.")


def main() -> int:
    archive, table = FOLDER / "online_retail_ii.zip", FOLDER / "online_retail_ii.csv"
    download(archive)
    convert(archive, table)
    done = import_csv(table, "online-retail", currency="GBP", columns={"product": "Description"}, replace=True)
    print(f"Imported {done.kept:,} of {done.lines:,} lines as “online-retail”, "
          f"{done.dataset.first_date} to {done.dataset.last_date}.")
    for note in done.dataset.notes:
        print(f"- {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
