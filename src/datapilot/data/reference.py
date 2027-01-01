"""Trusted reference queries and hand-derived answers for the retail fixture.

This is evaluation ground truth: never place this SQL or these expected values
in model prompts, retrieval indexes or memory.

Only the cases defined here can run. Callers choose a case by ID and cannot
supply SQL or parameters. Expected values were worked out by hand from the
fixture rows (see docs/DATA_DICTIONARY.md), not copied from query output.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from datapilot.data.fixture import (
    DATA_VERSION,
    DATASET_ID,
    SCHEMA_VERSION,
    data_digest,
)


class UnknownCaseError(ValueError):
    """The requested ID is not one of the predefined reference cases."""


@dataclass(frozen=True)
class ReferenceCase:
    case_id: str
    question: str
    sql: str
    params: Mapping[str, str]
    columns: tuple[str, ...]
    units: Mapping[str, str]  # numeric columns only
    ordering: str
    expected: tuple[tuple[Any, ...], ...]


# Periods are half-open [start, end) so adjacent quarters never share a day.
_QUARTERS = MappingProxyType(
    {
        "prior_start": "2025-07-01",
        "current_start": "2025-10-01",
        "current_end": "2026-01-01",
    }
)

_PERIOD_TOTALS = """
    COALESCE(SUM(CASE WHEN o.order_date >= :prior_start AND o.order_date < :current_start
                      THEN oi.quantity * oi.unit_price_cents END), 0) AS prior_cents,
    COALESCE(SUM(CASE WHEN o.order_date >= :current_start AND o.order_date < :current_end
                      THEN oi.quantity * oi.unit_price_cents END), 0) AS current_cents
"""

# Outer joins keep regions and products without sales, reported as 0.
_REGION_TOTALS = f"""
WITH totals AS (
    SELECT c.region AS name, {_PERIOD_TOTALS}
    FROM customers AS c
    LEFT JOIN orders AS o ON o.customer_id = c.customer_id
    LEFT JOIN order_items AS oi ON oi.order_id = o.order_id
    GROUP BY c.region
)"""

_PRODUCT_TOTALS = f"""
WITH totals AS (
    SELECT p.product_name AS name, {_PERIOD_TOTALS}
    FROM products AS p
    LEFT JOIN order_items AS oi ON oi.product_id = p.product_id
    LEFT JOIN orders AS o ON o.order_id = oi.order_id
    GROUP BY p.product_id, p.product_name
)"""

_OVERALL_TOTALS = f"""
WITH totals AS (
    SELECT {_PERIOD_TOTALS}
    FROM orders AS o
    JOIN order_items AS oi ON oi.order_id = o.order_id
)"""

# Relative change is NULL (not applicable) when the prior quarter is zero.
_CHANGE = """
    current_cents - prior_cents AS change_cents,
    CASE WHEN prior_cents = 0 THEN NULL
         ELSE CAST(ROUND(10000.0 * (current_cents - prior_cents) / prior_cents) AS INTEGER)
    END AS change_bps
"""

_CENTS = "USD cents"
_TOTAL_UNITS = MappingProxyType({"prior_cents": _CENTS, "current_cents": _CENTS})
_CHANGE_UNITS = MappingProxyType(
    {
        **_TOTAL_UNITS,
        "change_cents": _CENTS,
        "change_bps": "basis points of prior quarter; null if prior is 0",
    }
)
_CHANGE_COLUMNS = ("prior_cents", "current_cents", "change_cents", "change_bps")

_ALL_CASES = (
    ReferenceCase(
        case_id="RQ-01",
        question="What were gross sales and order counts in 2025-Q3 and 2025-Q4?",
        sql="""
            WITH periods (quarter, start_date, end_date) AS (
                VALUES ('2025-Q3', :prior_start, :current_start),
                       ('2025-Q4', :current_start, :current_end)
            )
            SELECT p.quarter,
                   COUNT(DISTINCT o.order_id) AS order_count,
                   COALESCE(SUM(oi.quantity * oi.unit_price_cents), 0) AS gross_sales_cents
            FROM periods AS p
            LEFT JOIN orders AS o
                ON o.order_date >= p.start_date AND o.order_date < p.end_date
            LEFT JOIN order_items AS oi ON oi.order_id = o.order_id
            GROUP BY p.quarter
            ORDER BY p.quarter""",
        params=_QUARTERS,
        columns=("quarter", "order_count", "gross_sales_cents"),
        units=MappingProxyType({"order_count": "orders", "gross_sales_cents": _CENTS}),
        ordering="quarter ascending",
        expected=(("2025-Q3", 4, 45000), ("2025-Q4", 4, 48200)),
    ),
    ReferenceCase(
        case_id="RQ-02",
        question="What were gross sales by region in 2025-Q3 (prior) and 2025-Q4 (current)?",
        sql=f"""{_REGION_TOTALS}
            SELECT name AS region, prior_cents, current_cents
            FROM totals ORDER BY region""",
        params=_QUARTERS,
        columns=("region", "prior_cents", "current_cents"),
        units=_TOTAL_UNITS,
        ordering="region ascending",
        expected=(
            ("Central", 0, 0),
            ("East", 0, 5300),
            ("North", 16000, 29000),
            ("South", 17000, 5500),
            ("West", 12000, 8400),
        ),
    ),
    ReferenceCase(
        case_id="RQ-03",
        question="What were gross sales by product in 2025-Q3 (prior) and 2025-Q4 (current)?",
        sql=f"""{_PRODUCT_TOTALS}
            SELECT name AS product_name, prior_cents, current_cents
            FROM totals ORDER BY product_name""",
        params=_QUARTERS,
        columns=("product_name", "prior_cents", "current_cents"),
        units=_TOTAL_UNITS,
        ordering="product_name ascending",
        expected=(
            ("Backpack", 20000, 12600),
            ("Desk Chair", 15000, 29000),
            ("Desk Lamp", 0, 0),
            ("Notebook", 10000, 6600),
        ),
    ),
    ReferenceCase(
        case_id="RQ-04",
        question="How did overall gross sales change from 2025-Q3 to 2025-Q4?",
        sql=f"""{_OVERALL_TOTALS}
            SELECT prior_cents, current_cents, {_CHANGE} FROM totals""",
        params=_QUARTERS,
        columns=_CHANGE_COLUMNS,
        units=_CHANGE_UNITS,
        ordering="single row",
        expected=((45000, 48200, 3200, 711),),
    ),
    ReferenceCase(
        case_id="RQ-05",
        question="How did gross sales change by region from 2025-Q3 to 2025-Q4?",
        sql=f"""{_REGION_TOTALS}
            SELECT name AS region, prior_cents, current_cents, {_CHANGE}
            FROM totals ORDER BY change_cents DESC, region""",
        params=_QUARTERS,
        columns=("region", *_CHANGE_COLUMNS),
        units=_CHANGE_UNITS,
        ordering="change_cents descending, then region ascending",
        expected=(
            ("North", 16000, 29000, 13000, 8125),
            ("East", 0, 5300, 5300, None),
            ("Central", 0, 0, 0, None),
            ("West", 12000, 8400, -3600, -3000),
            ("South", 17000, 5500, -11500, -6765),
        ),
    ),
    ReferenceCase(
        case_id="RQ-06",
        question="How did gross sales change by product from 2025-Q3 to 2025-Q4?",
        sql=f"""{_PRODUCT_TOTALS}
            SELECT name AS product_name, prior_cents, current_cents, {_CHANGE}
            FROM totals ORDER BY change_cents DESC, product_name""",
        params=_QUARTERS,
        columns=("product_name", *_CHANGE_COLUMNS),
        units=_CHANGE_UNITS,
        ordering="change_cents descending, then product_name ascending",
        expected=(
            ("Desk Chair", 15000, 29000, 14000, 9333),
            ("Desk Lamp", 0, 0, 0, None),
            ("Notebook", 10000, 6600, -3400, -3400),
            ("Backpack", 20000, 12600, -7400, -3700),
        ),
    ),
    ReferenceCase(
        case_id="RQ-07",
        question="Which product categories sold in each region in 2025-Q4, and for how much?",
        sql="""
            SELECT c.region, p.category,
                   SUM(oi.quantity * oi.unit_price_cents) AS gross_sales_cents
            FROM orders AS o
            JOIN customers AS c ON c.customer_id = o.customer_id
            JOIN order_items AS oi ON oi.order_id = o.order_id
            JOIN products AS p ON p.product_id = oi.product_id
            WHERE o.order_date >= :period_start AND o.order_date < :period_end
            GROUP BY c.region, p.category
            ORDER BY c.region, p.category""",
        params=MappingProxyType({"period_start": "2025-10-01", "period_end": "2026-01-01"}),
        columns=("region", "category", "gross_sales_cents"),
        units=MappingProxyType({"gross_sales_cents": _CENTS}),
        ordering="region ascending, then category ascending; pairs without sales omitted",
        expected=(
            ("East", "Accessories", 4200),
            ("East", "Stationery", 1100),
            ("North", "Furniture", 29000),
            ("South", "Stationery", 5500),
            ("West", "Accessories", 8400),
        ),
    ),
    ReferenceCase(
        case_id="RQ-08",
        question="What were gross sales in 2026-Q2, a quarter without orders?",
        sql="""
            SELECT COUNT(DISTINCT o.order_id) AS order_count,
                   COALESCE(SUM(oi.quantity * oi.unit_price_cents), 0) AS gross_sales_cents
            FROM orders AS o
            JOIN order_items AS oi ON oi.order_id = o.order_id
            WHERE o.order_date >= :period_start AND o.order_date < :period_end""",
        params=MappingProxyType({"period_start": "2026-04-01", "period_end": "2026-07-01"}),
        columns=("order_count", "gross_sales_cents"),
        units=MappingProxyType({"order_count": "orders", "gross_sales_cents": _CENTS}),
        ordering="single row",
        expected=((0, 0),),
    ),
)

REFERENCE_CASES: Mapping[str, ReferenceCase] = MappingProxyType(
    {case.case_id: case for case in _ALL_CASES}
)


def run_case(conn: sqlite3.Connection, case_id: str) -> dict[str, Any]:
    """Run one predefined case and compare it with its expected answer."""
    try:
        case = REFERENCE_CASES[case_id]
    except KeyError:
        raise UnknownCaseError(
            f"unknown reference case {case_id!r}; choose from {', '.join(REFERENCE_CASES)}"
        ) from None
    return _evaluate(conn, case)


def build_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Run every case and return a deterministic, JSON-serializable report."""
    results = [run_case(conn, case_id) for case_id in REFERENCE_CASES]
    passed = sum(result["passed"] for result in results)
    return {
        "dataset_id": DATASET_ID,
        "data_version": DATA_VERSION,
        "schema_version": SCHEMA_VERSION,
        "data_sha256": data_digest(conn),
        "summary": {"total": len(results), "passed": passed, "failed": len(results) - passed},
        "cases": results,
    }


def _evaluate(conn: sqlite3.Connection, case: ReferenceCase) -> dict[str, Any]:
    cursor = conn.execute(case.sql, dict(case.params))
    columns = [description[0] for description in cursor.description]
    actual = [list(row) for row in cursor]
    expected = [list(row) for row in case.expected]
    return {
        "case_id": case.case_id,
        "question": case.question,
        "params": dict(case.params),
        "columns": columns,
        "units": dict(case.units),
        "ordering": case.ordering,
        "expected": expected,
        "actual": actual,
        # Comparing JSON text also catches type drift: 45000 == 45000.0 in Python.
        "passed": columns == list(case.columns) and json.dumps(actual) == json.dumps(expected),
    }
