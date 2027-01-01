"""Trusted SQL for each group's share of all gross sales, units or orders in one period."""

from __future__ import annotations

from datapilot.compare import SOURCES
from datapilot.datasets import DIMENSIONS
from datapilot.measures import shared, total_sql
from datapilot.plan import Period, ShareMeaning

AMOUNT = "oi.quantity * oi.unit_price_cents"


def in_period(period: Period | None) -> tuple[str, dict[str, str]]:
    """Return a condition on the order date and its parameters; both empty for all dates."""
    if period is None:
        return "", {}
    return "o.order_date >= :period_start AND o.order_date < :period_end", {
        "period_start": period.start.isoformat(),
        "period_end": period.end.isoformat(),
    }


def share_query(meaning: ShareMeaning) -> tuple[str, dict[str, str]]:
    """Return one SELECT and its parameters.

    The total is calculated without the grouping joins, so adding up the groups is a
    real check on it. Groups without sales are kept, with zero. Shares are in basis
    points, rounded half up in whole-number arithmetic, and null if the total is zero.
    """
    dimension = meaning.dimension
    condition, params = in_period(meaning.period)
    where = f"\n    WHERE {condition}" if condition else ""
    part, total, _ = shared(meaning.metric)
    sql = f"""WITH overall AS (
    SELECT {total_sql(meaning.metric)} AS {total}
    FROM orders AS o JOIN order_items AS oi ON oi.order_id = o.order_id{where}
), grouped AS (
    SELECT {DIMENSIONS[dimension]} AS {dimension},
        {total_sql(meaning.metric, condition)} AS {part}
    FROM {SOURCES[dimension]}
    GROUP BY {DIMENSIONS[dimension]}
)
SELECT {dimension}, {part}, {total},
    (20000 * {part} + {total})
        / NULLIF(2 * {total}, 0) AS share_bps
FROM grouped CROSS JOIN overall
ORDER BY {part} DESC, {dimension}"""
    return sql, params
