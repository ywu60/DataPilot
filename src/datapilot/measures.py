"""The measures whose parts add up to a total, and the SQL and columns for each.

Only these can be compared or shown as shares. Groups must add up to a separately calculated
total, so a group may count nothing twice: one order can contain several products, so orders
can be split by region only. Average order value and customers do not add up at all.
"""

from __future__ import annotations

from typing import Iterable

from datapilot.datasets import DIMENSIONS

GROSS = "gross_sales_cents"
_SUMMED = {GROSS: "oi.quantity * oi.unit_price_cents", "units": "oi.quantity"}
_NAMES = {GROSS: "cents", "units": "units", "orders": "orders"}
ADDITIVE = tuple(_NAMES)


def cannot_split(metric: str, groups: Iterable[str]) -> str:
    """Our reason why shares or changes of a measure are not available, or "" if they are."""
    if metric and metric not in ADDITIVE:
        return "Shares and changes between two periods are available only for gross sales, units and orders."
    if metric == "orders" and set(groups) - {"region"}:
        return "Orders can be compared or shown as shares by region only, because one order can contain several products."
    return ""


def splits(metric: str) -> tuple[str, ...]:
    """The dimensions whose groups add up to the total."""
    return ("region",) if metric == "orders" else tuple(DIMENSIONS)


def total_sql(metric: str, condition: str = "") -> str:
    """The total of a measure, for the rows that meet a condition."""
    if metric == "orders":
        counted = f"CASE WHEN {condition} THEN o.order_id END" if condition else "o.order_id"
        return f"COUNT(DISTINCT {counted})"
    summed = _SUMMED[metric]
    if condition:
        summed = f"CASE WHEN {condition}\n                      THEN {summed} END"
    return f"COALESCE(SUM({summed}), 0)"


def compared(metric: str) -> tuple[str, str, str, str]:
    """The result columns of a comparison: earlier, later, change and change in basis points."""
    name = _NAMES[metric]
    return f"prior_{name}", f"current_{name}", f"change_{name}", "change_bps"


def shared(metric: str) -> tuple[str, str, str]:
    """The result columns of shares: the group, the total and the share in basis points."""
    name = "sales_cents" if metric == GROSS else _NAMES[metric]
    return f"group_{name}", f"total_{name}", "share_bps"
