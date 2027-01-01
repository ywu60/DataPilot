"""Load sales from a CSV file into the tables that every dataset has.

The file is untrusted. It is only read: each row becomes values for fixed INSERT statements, and
nothing in it can name a table or a column. Each line of the file is one product on one order.

Lines that are not sales or cannot be read are left out and counted. The counts are kept with the
dataset and shown with every answer, so that a total is never silently incomplete.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterator, Mapping, Sequence
from urllib.parse import quote

from datapilot.data.fixture import DDL
from datapilot.datasets import DATASETS, UNKNOWN, Dataset
from datapilot.evidence import SYMBOLS
from datapilot.gateway import Limits
from datapilot.storage import home, private_folder

FORMAT_VERSION = 1
MAX_LINES = 2_000_000
REGION_WORDS = ("country", "state", "territory")  # other names for a region, which the user may also use
MAX_NAMES = 20_000  # products; regions and categories are limited by MAX_GROUPS
MAX_GROUPS = 200
MAX_NAME_CHARS = 120
MAX_LINE_CENTS = 10**12  # also keeps every sum far inside SQLite's whole numbers
MAX_TOTAL_CENTS = 4 * 10**14
# A file is much larger than the demo data, and its groups must all be read to be added up.
LIMITS = Limits(timeout_seconds=20.0, max_steps=2_000_000_000, max_rows=25_000, max_result_chars=5_000_000)

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
REQUIRED = ("order", "date", "product", "quantity", "price")
# Header names for each part, without spaces and signs. The first one that the file has is used.
HEADERS: Mapping[str, tuple[str, ...]] = {
    "order": ("invoice", "invoiceno", "invoicenumber", "invoiceid", "order", "orderid", "orderno", "ordernumber",
              "transactionid"),
    "date": ("invoicedate", "orderdate", "date", "transactiondate", "saledate"),
    "product": ("productname", "product", "description", "productdescription", "itemname", "item"),
    "quantity": ("quantity", "qty", "units", "unitssold"),
    "price": ("unitprice", "price", "priceeach", "itemprice"),
    "customer": ("customerid", "customer", "customername", "customernumber", "customerno"),
    "region": ("region", "country", "territory", "state"),
    "category": ("category", "productcategory", "department"),
}
DATE_ORDERS = ("ymd", "dmy", "mdy")
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?")
_SLASHED = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?: .*)?")
_NUMBER = re.compile(r"([-+]?)[$£€]?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)")

_RETURNS = "returns, cancellations or corrections, with a quantity or price below zero"
_INCOMPLETE = "lines without an order, date, product, quantity or price"
_UNREADABLE = "lines with a date or number that could not be read"


class ImportProblem(ValueError):
    """The file cannot be imported. The message says what to change."""


@dataclass(frozen=True)
class Imported:
    dataset: Dataset
    columns: Mapping[str, str]  # part -> header
    lines: int
    kept: int


def folder() -> Path:
    return home() / "datasets"


def available() -> dict[str, Dataset]:
    """The built-in datasets, and then the imported ones."""
    found = dict(DATASETS)
    for path in sorted(folder().glob("*.sqlite")):
        if NAME.fullmatch(path.stem) and path.stem not in DATASETS:
            try:
                found[path.stem] = _open(path)
            except (sqlite3.Error, ValueError, KeyError, TypeError):
                continue  # not ours, or from another version; importing again replaces it
    return found


def import_csv(
    source: Path,
    name: str,
    currency: str = "USD",
    columns: Mapping[str, str] | None = None,
    dates: str = "",
    encoding: str = "utf-8-sig",
    replace: bool = False,
) -> Imported:
    """Create the dataset ``name`` from a CSV file. An existing one is kept if anything fails."""
    if not NAME.fullmatch(name):
        raise ImportProblem("the name may have up to 40 small letters, digits and hyphens")
    if name in DATASETS:
        raise ImportProblem(f"{name} is a built-in dataset; choose another name")
    if currency not in SYMBOLS:
        raise ImportProblem(f"the currency must be one of {', '.join(SYMBOLS)}")
    if dates and dates not in DATE_ORDERS:
        raise ImportProblem(f"the order of dates must be one of {', '.join(DATE_ORDERS)}")
    target = folder() / f"{name}.sqlite"
    if target.exists() and not replace:
        raise ImportProblem(f"there is already a dataset named {name}; choose another name, or add --replace")
    try:
        found = _columns(source, encoding, columns or {})
        dates = dates or _date_order(source, encoding, found["date"])
        private_folder(target.parent)
        draft = target.with_suffix(".new")
        draft.unlink(missing_ok=True)
        try:
            lines, kept = _build(draft, source, encoding, found, dates, currency)
            os.replace(draft, target)
        finally:
            draft.unlink(missing_ok=True)
    except UnicodeDecodeError:
        raise ImportProblem("the file is not UTF-8 text; try --encoding cp1252 for a file from Excel") from None
    except LookupError:
        raise ImportProblem("that encoding is not known") from None
    except csv.Error as error:
        raise ImportProblem(f"the file is not valid CSV: {error}") from None
    return Imported(_open(target), found, lines, kept)


def _open(path: Path) -> Dataset:
    def connect() -> sqlite3.Connection:
        # The engine opens the file for reading only, whatever a query asks for.
        return sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True)

    with closing(connect()) as conn:
        info = json.loads(conn.execute("SELECT info FROM import_info").fetchone()[0])
    if info["format"] != FORMAT_VERSION:
        raise ValueError("another format")
    return Dataset(
        path.stem, info["version"], date.fromisoformat(info["first_date"]), date.fromisoformat(info["last_date"]),
        connect, currency=info["currency"], synthetic=False, notes=tuple(info["notes"]), region_word=info.get("region_word", "") if info.get("region_word") in REGION_WORDS else "", limits=LIMITS,
    )


# Reading the file

def _rows(source: Path, encoding: str) -> Iterator[list[str]]:
    with source.open(encoding=encoding, newline="") as file:
        first = file.readline(100_000)
        file.seek(0)
        separator = max(",;\t", key=first.count)
        yield from csv.reader(file, delimiter=separator, strict=True)


def _plain(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", header.lower())


def _columns(source: Path, encoding: str, chosen: Mapping[str, str]) -> dict[str, str]:
    headers = [header.strip() for header in next(_rows(source, encoding), [])]
    if unknown := set(chosen) - set(HEADERS):
        raise ImportProblem(f"there is no part named {sorted(unknown)[0]}; use {', '.join(HEADERS)}")
    found = {}
    for part, names in HEADERS.items():
        if part in chosen:
            if headers.count(chosen[part]) != 1:
                raise ImportProblem(f"the file does not have exactly one column named {chosen[part]}")
            found[part] = chosen[part]
            continue
        for name in names:
            matches = [header for header in headers if _plain(header) == name]
            if len(matches) > 1:
                raise ImportProblem(f"several columns could be the {part}; choose one with --column {part}=HEADER")
            if matches:
                found[part] = matches[0]
                break
    if missing := [part for part in REQUIRED if part not in found]:
        raise ImportProblem(
            f"no column was recognized for: {', '.join(missing)}. Name it, for example --column {missing[0]}=HEADER. "
            f"The file has: {', '.join(headers[:30]) or 'no header'}")
    if len(set(found.values())) != len(found):
        raise ImportProblem("one column cannot be used for two parts")
    return found


def _cells(source: Path, encoding: str, columns: Mapping[str, str]) -> Iterator[dict[str, str] | None]:
    """The needed cells of each line, or None for a line that is too short. Empty lines are skipped."""
    rows = _rows(source, encoding)
    headers = [header.strip() for header in next(rows)]
    places = {part: headers.index(header) for part, header in columns.items()}
    for row in rows:
        if any(cell.strip() for cell in row):
            yield None if len(row) != len(headers) else {part: row[i].strip() for part, i in places.items()}


def _date_order(source: Path, encoding: str, column: str) -> str:
    """Find out whether 05/03/2025 is in March or May. If no date settles it, ask."""
    seen: set[str] = set()
    for cells in _cells(source, encoding, {"date": column}):
        text = cells["date"] if cells else ""
        if _ISO.fullmatch(text):
            seen.add("ymd")
        elif match := _SLASHED.fullmatch(text):
            seen.add("dmy" if int(match[1]) > 12 else "mdy" if int(match[2]) > 12 else "unclear")
    settled = seen - {"unclear"}
    if len(settled) == 1 and not (settled == {"ymd"} and "unclear" in seen):
        return settled.pop()
    if not seen:
        raise ImportProblem("the dates could not be read; use 2025-03-31, 31/03/2025 or 03/31/2025")
    raise ImportProblem(
        "the dates can be read in two ways; add --dates dmy for day/month/year or --dates mdy for month/day/year"
        if len(settled) < 2 else "the dates are not all written in the same order; use 2025-03-31 for all")


def _date(text: str, order: str) -> date | None:
    try:
        if order == "ymd":
            match = _ISO.fullmatch(text)
            found = date(int(match[1]), int(match[2]), int(match[3])) if match else None
        else:
            match = _SLASHED.fullmatch(text)
            if not match:
                return None
            first, second, year = map(int, match.groups())
            found = date(year, second, first) if order == "dmy" else date(year, first, second)
    except ValueError:
        return None
    return found if found and 2000 <= found.year <= 2099 else None  # questions can name only these years


def _number(text: str) -> Decimal | None:
    match = _NUMBER.fullmatch(text.replace(" ", ""))
    return Decimal(match[1] + match[2].replace(",", "")) if match and len(text) <= 30 else None


def _label(text: str) -> str:
    return " ".join(text.split())[:MAX_NAME_CHARS]


# Writing the dataset

class _Ids:
    """Gives each name a number. Names that differ only in capitals are the same."""

    def __init__(self) -> None:
        self.ids: dict[tuple[str, ...], int] = {}

    def get(self, *names: str) -> tuple[int, bool]:
        key = tuple(name.casefold() for name in names)
        if key in self.ids:
            return self.ids[key], False
        self.ids[key] = len(self.ids) + 1
        return self.ids[key], True


def _build(
    draft: Path, source: Path, encoding: str, columns: Mapping[str, str], dates: str, currency: str
) -> tuple[int, int]:
    left_out: Counter[str] = Counter()
    changed: Counter[str] = Counter()
    products, customers, labels = _Ids(), _Ids(), {"region": {}, "category": {}}
    orders: dict[str, list[int | str]] = {}  # number, last line, customer, date
    categories: dict[int, str] = {}
    lines = kept = total = 0
    first = last = ""
    os.close(os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))

    with closing(sqlite3.connect(draft)) as conn:
        conn.execute("PRAGMA journal_mode = OFF")  # a failed draft is deleted
        conn.execute("PRAGMA synchronous = OFF")
        for ddl in DDL.values():
            conn.execute(ddl)
        items: list[tuple[int, ...]] = []

        def label(part: str, text: str) -> str:
            known = labels[part]
            name = _label(text) or UNKNOWN
            if len(known) >= MAX_GROUPS and name.casefold() not in known:
                raise ImportProblem(f"the {part} column has more than {MAX_GROUPS} different values")
            return known.setdefault(name.casefold(), name)

        for cells in _cells(source, encoding, columns):
            lines += 1
            if lines > MAX_LINES:
                raise ImportProblem(f"the file has more than {MAX_LINES:,} lines")
            if cells is None or not all(cells[part] for part in REQUIRED):
                left_out[_INCOMPLETE] += 1
                continue
            day, quantity, price = _date(cells["date"], dates), _number(cells["quantity"]), _number(cells["price"])
            if day is None or quantity is None or price is None or quantity != int(quantity):
                left_out[_UNREADABLE] += 1
                continue
            if quantity <= 0 or price < 0:
                left_out[_RETURNS] += 1
                continue
            cents = int((price * 100).quantize(Decimal(1), ROUND_HALF_UP))
            changed["rounded"] += cents != price * 100
            if quantity * cents > MAX_LINE_CENTS:
                raise ImportProblem(f"line {lines + 1} has an amount that is too large")
            total += int(quantity) * cents

            product = _label(cells["product"])
            product_id, new = products.get(product)
            category = label("category", cells.get("category", ""))
            if new:
                if product_id > MAX_NAMES:
                    raise ImportProblem(f"the file has more than {MAX_NAMES:,} different products")
                categories[product_id] = category
                conn.execute("INSERT INTO products VALUES (?, ?, ?)", (product_id, product, category))
            changed["category"] += categories[product_id] != category

            order = orders.get(cells["order"])
            region = label("region", cells.get("region", ""))
            customer = _label(cells.get("customer", "")) or UNKNOWN
            # One row for each region of a customer, so that every sale keeps its own region.
            customer_id, new = customers.get(customer, region)
            if new:
                conn.execute("INSERT INTO customers VALUES (?, ?, ?)", (customer_id, customer, region))
            if order is None:
                order = orders[cells["order"]] = [len(orders) + 1, 0, customer_id, str(day)]
                conn.execute("INSERT INTO orders VALUES (?, ?, ?)", (order[0], customer_id, str(day)))
            elif order[2:] != [customer_id, str(day)]:
                changed["order"] += 1
            order[1] += 1
            first, last = min(first or order[3], order[3]), max(last, order[3])
            items.append((order[0], order[1], product_id, int(quantity), cents))
            kept += 1
            if len(items) >= 20_000:
                conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", items)
                items.clear()
        conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", items)
        if not kept:
            raise ImportProblem("no line of the file is a sale that could be read: " + (_counts(left_out) or "it is empty"))
        if total > MAX_TOTAL_CENTS:
            raise ImportProblem("the sales add up to more than DataPilot can calculate exactly")
        conn.execute("CREATE INDEX items_by_product ON order_items (product_id)")
        conn.execute("CREATE INDEX orders_by_customer ON orders (customer_id)")
        conn.execute("CREATE TABLE import_info (info TEXT NOT NULL)")  # no query may read it
        with source.open("rb") as file:
            version = hashlib.file_digest(file, "sha256").hexdigest()[:12]
        info = {
            "format": FORMAT_VERSION, "version": version, "currency": currency, "first_date": first, "last_date": last,
            "region_word": next((word for word in REGION_WORDS if word in columns.get("region", "").lower()), ""),
            "notes": _notes(lines, left_out, changed, columns, labels, customers),
        }
        conn.execute("INSERT INTO import_info VALUES (?)", (json.dumps(info),))
        conn.commit()
    return lines, kept


def _counts(left_out: Mapping[str, int]) -> str:
    return "; ".join(f"{count:,} {reason}" for reason, count in left_out.items())


def _notes(
    lines: int, left_out: Mapping[str, int], changed: Mapping[str, int], columns: Mapping[str, str],
    labels: Mapping[str, Mapping[str, str]], customers: _Ids,
) -> Sequence[str]:
    notes = []
    if left_out:
        notes.append(f"{sum(left_out.values()):,} of {lines:,} lines in the file were left out: {_counts(left_out)}.")
    if left_out.get(_RETURNS):
        notes.append("Returned and cancelled goods still count as sold, because gross sales are before refunds.")
    for part in ("region", "category", "customer"):
        if part not in columns:
            notes.append(f"The file has no {part}, so it appears as “{UNKNOWN}”.")
    if "customer" in columns and any(key[0] == UNKNOWN.casefold() for key in customers.ids):
        notes.append(f"Some orders have no customer. They appear as “{UNKNOWN}” and are not in the number of customers.")
    if changed["rounded"]:
        notes.append(f"{changed['rounded']:,} unit prices were rounded to whole cents.")
    if changed["category"]:
        notes.append(f"{changed['category']:,} lines give a product another category than its first one, which is used.")
    if changed["order"]:
        notes.append(f"{changed['order']:,} lines differ from the first line of their order in the date, customer or "
                     "region. The first line counts for the whole order.")
    return notes
