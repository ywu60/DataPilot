"""Write one query result as a CSV file for a spreadsheet.

Amounts are plain decimal numbers with the currency in the header, and percentages are numbers out
of 100. Results of a planner's own SQL stay raw, because their units are not known.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Any

from datapilot.evidence import unit_of
from datapilot.plan import QueryRecord


def csv_bytes(record: QueryRecord) -> bytes:
    """All rows of a result. The mark at the start tells Excel that the text is UTF-8."""
    out = io.StringIO()
    writer = csv.writer(out)
    units = [unit_of(record, column) for column in record.columns]
    writer.writerow([_safe(_header(record, column, unit)) for column, unit in zip(record.columns, units)])
    for row in record.rows:
        writer.writerow([_cell(value, unit) for value, unit in zip(row, units)])
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8", "backslashreplace")


def csv_files(records: list[QueryRecord]) -> dict[str, bytes]:
    return {f"{record.query_id}.csv": csv_bytes(record) for record in records if record.status == "ok"}


def _header(record: QueryRecord, column: str, unit: str) -> str:
    if unit == "USD cents":
        return f"{column.removesuffix('_cents')} ({record.currency})"
    return f"{column.removesuffix('_bps')} (%)" if unit == "basis points" else column


def _cell(value: Any, unit: str) -> Any:
    if value is None:
        return ""
    if isinstance(value, str):
        return _safe(value)
    return Decimal(str(value)) / 100 if unit in ("USD cents", "basis points") else value


def _safe(text: str) -> str:
    """A spreadsheet would run text that starts like a formula, and names come from outside."""
    return f"'{text}" if text.lstrip()[:1] in ("=", "+", "-", "@") or text[:1] in ("\t", "\r", "\n") else text
