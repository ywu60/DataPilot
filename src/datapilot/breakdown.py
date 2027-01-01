"""Trusted SQL for gross sales by one dimension in one period, and its checks."""

from __future__ import annotations

from typing import Sequence

from datapilot.compare import SOURCES
from datapilot.datasets import DIMENSIONS
from datapilot.plan import BreakdownMeaning, MetricMeaning, QueryRecord
from datapilot.share import AMOUNT, in_period

AMOUNT_COLUMN = "gross_sales_cents"

_Query = tuple[str, dict[str, str]]


def breakdown_queries(
    meaning: BreakdownMeaning,
) -> tuple[tuple[MetricMeaning, *_Query], tuple[BreakdownMeaning, *_Query]]:
    """Return (meaning, SQL, parameters) for the total, then for every group.

    The total is calculated without the grouping joins, so adding up the groups is a
    real check on it. Groups without sales are kept, with zero.
    """
    dimension, period = meaning.dimension, meaning.period
    condition, params = in_period(period)
    where = f"\nWHERE {condition}" if condition else ""
    amount = f"CASE WHEN {condition}\n        THEN {AMOUNT} END" if condition else AMOUNT
    total = f"""SELECT COALESCE(SUM({AMOUNT}), 0) AS {AMOUNT_COLUMN}
FROM orders AS o JOIN order_items AS oi ON oi.order_id = o.order_id{where}"""
    grouped = f"""SELECT {DIMENSIONS[dimension]} AS {dimension},
    COALESCE(SUM({amount}), 0) AS {AMOUNT_COLUMN}
FROM {SOURCES[dimension]}
GROUP BY {DIMENSIONS[dimension]}
ORDER BY {AMOUNT_COLUMN} DESC, {dimension}"""
    overall = MetricMeaning(AMOUNT_COLUMN, periods=(period,) if period else ())
    return (overall, total, params), (meaning, grouped, params)


def breakdown_error(
    overall: QueryRecord, grouped: QueryRecord, known_groups: Sequence[str]
) -> str | None:
    """Check that a complete result has every known group once and adds up to the total."""
    if overall.columns != (AMOUNT_COLUMN,) or len(overall.rows) != 1:
        return f"{overall.query_id} is not a single total"
    if len(grouped.columns) != 2 or grouped.columns[1] != AMOUNT_COLUMN:
        return f"{grouped.query_id} does not have the expected columns"
    total = overall.rows[0][0]
    names = [name for name, _ in grouped.rows]
    amounts = [amount for _, amount in grouped.rows]
    if any(type(value) is not int or value < 0 for value in (total, *amounts)):
        return "an amount is not a whole number of cents"
    if len(set(names)) != len(names):
        return f"{grouped.query_id} contains a group more than once"
    if set(names) != set(known_groups):
        return f"{grouped.query_id} does not contain exactly the known groups"
    if sum(amounts) != total:
        return (
            f"{grouped.query_id} does not reconcile with {overall.query_id}: "
            f"the groups add up to {sum(amounts)}, expected {total}"
        )
    return None
