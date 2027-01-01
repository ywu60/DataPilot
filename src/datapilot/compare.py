"""Trusted SQL for comparing gross sales, units or orders between two periods."""

from __future__ import annotations

from datapilot.datasets import DIMENSIONS
from datapilot.measures import compared, total_sql
from datapilot.plan import CompareStep, ComparisonMeaning, QueryRecord

# Every group, with its sales if it has any.
SOURCES = {
    "region": """customers AS c
        LEFT JOIN orders AS o ON o.customer_id = c.customer_id
        LEFT JOIN order_items AS oi ON oi.order_id = o.order_id""",
    "product": """products AS p
        LEFT JOIN order_items AS oi ON oi.product_id = p.product_id
        LEFT JOIN orders AS o ON o.order_id = oi.order_id""",
}
SOURCES["category"] = SOURCES["product"]

_PERIODS = ("o.order_date >= :prior_start AND o.order_date < :prior_end",
            "o.order_date >= :current_start AND o.order_date < :current_end")


def comparison_queries(step: CompareStep) -> list[tuple[ComparisonMeaning, str, dict[str, str]]]:
    """Return (meaning, SQL, parameters): the overall change, then each dimension."""
    params = {
        "prior_start": step.prior.start.isoformat(),
        "prior_end": step.prior.end.isoformat(),
        "current_start": step.current.start.isoformat(),
        "current_end": step.current.end.isoformat(),
    }
    prior, current, change, _ = compared(step.metric)
    totals = ",\n    ".join(f"{total_sql(step.metric, when)} AS {name}" for when, name in zip(_PERIODS, (prior, current)))
    # Percentages are in basis points, and null when the denominator is zero.
    changes = f"""{prior}, {current}, {current} - {prior} AS {change},
    ROUND(10000.0 * ({current} - {prior}) / NULLIF({prior}, 0)) AS change_bps"""
    queries = [
        (
            ComparisonMeaning(step.prior, step.current, metric=step.metric),
            f"""WITH totals AS (
    SELECT {totals}
    FROM orders AS o JOIN order_items AS oi ON oi.order_id = o.order_id
)
SELECT {changes} FROM totals""",
            params,
        )
    ]
    for dimension in step.dimensions:
        queries.append(
            (
                ComparisonMeaning(step.prior, step.current, dimension, step.metric),
                f"""WITH totals AS (
    SELECT {DIMENSIONS[dimension]} AS {dimension}, {totals}
    FROM {SOURCES[dimension]}
    GROUP BY {DIMENSIONS[dimension]}
)
SELECT {dimension}, {changes},
    ROUND(10000.0 * ({current} - {prior})
          / NULLIF(SUM({current} - {prior}) OVER (), 0)) AS share_of_net_change_bps
FROM totals ORDER BY {change} DESC, {dimension}""",
                params,
            )
        )
    return queries


def reconciliation_error(overall: QueryRecord, grouped: QueryRecord) -> str | None:
    """Check that the groups add up to the separately calculated overall totals."""
    for column in overall.columns[:3]:  # earlier, later and change
        total = overall.rows[0][overall.columns.index(column)]
        index = grouped.columns.index(column)
        parts = sum(row[index] for row in grouped.rows)
        if grouped.truncated or parts != total:
            return (
                f"{grouped.query_id} does not reconcile with {overall.query_id}: "
                f"{column} is {parts}, expected {total}"
            )
    return None
