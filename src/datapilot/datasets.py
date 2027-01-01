"""Datasets DataPilot can analyse, and what planners may know about them."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Mapping

from datapilot.data import demo, fixture
from datapilot.gateway import Limits

# Approved ways to group or filter sales. Nothing outside this map reaches SQL.
DIMENSIONS: Mapping[str, str] = {
    "region": "c.region",
    "product": "p.product_name",
    "category": "p.category",
}

UNKNOWN = "Not recorded"  # the name of a region, category or customer that an imported file leaves out


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str


# Measures with an approved meaning, keyed by the result column that holds them.
METRICS: Mapping[str, Metric] = {
    "gross_sales_cents": Metric("Gross sales", "USD cents"),
    "average_order_value_cents": Metric("Average order value", "USD cents"),
    "orders": Metric("Orders", "orders"),
    "units": Metric("Units sold", "units"),
    "customers": Metric("Customers with orders", "customers"),
}

GLOSSARY = (
    "gross_sales: SUM(order_items.quantity * order_items.unit_price_cents), in USD cents. "
    "Taxes, refunds, discounts, shipping and costs are not recorded, so net revenue, "
    "profit and margin cannot be calculated.",
    "order count: number of distinct orders.order_id.",
    "units: SUM(order_items.quantity).",
    "average order value: gross_sales divided by order count.",
    "A sale belongs to its order's order_date and its customer's region.",
)


@dataclass(frozen=True)
class Dataset:
    dataset_id: str
    version: str
    first_date: date
    last_date: date
    connect: Callable[[], sqlite3.Connection]
    currency: str = "USD"
    synthetic: bool = True
    notes: tuple[str, ...] = ()  # what a reader must know about the data, shown with every answer
    limits: Limits = Limits()
    region_word: str = ""  # what the imported file calls a region, such as "country"


DATASETS: Mapping[str, Dataset] = {
    demo.DEMO_ID: Dataset(
        demo.DEMO_ID, demo.DEMO_VERSION, demo.FIRST_DATE, demo.LAST_DATE, demo.build_demo
    ),
    fixture.DATASET_ID: Dataset(
        fixture.DATASET_ID,
        fixture.DATA_VERSION,
        date(2025, 6, 30),
        date(2026, 1, 1),
        fixture.build_fixture,
    ),
}


@dataclass(frozen=True)
class Context:
    """Everything a planner is told: schema, definitions, coverage and labels."""

    dataset_id: str
    schema: Mapping[str, tuple[str, ...]]
    glossary: tuple[str, ...]
    first_date: date
    last_date: date
    dimension_values: Mapping[str, tuple[str, ...]]
    version: str = ""
    currency: str = "USD"
    left_out: Mapping[str, int] = field(default_factory=dict)  # dimensions whose names are not all listed here
    region_word: str = ""


def load_context(dataset: Dataset, conn: sqlite3.Connection) -> Context:
    """Read the context with trusted queries, before ``conn`` is guarded."""

    def column(sql: str) -> tuple[str, ...]:
        return tuple(row[0] for row in conn.execute(sql))

    return Context(
        dataset_id=dataset.dataset_id,
        schema={
            table: tuple(
                f"{row[1]} {row[2]}" for row in conn.execute(f"PRAGMA table_info({table})")
            )
            for table in fixture.DDL
        },
        glossary=tuple(line.replace("USD", dataset.currency) for line in GLOSSARY),
        first_date=dataset.first_date,
        last_date=dataset.last_date,
        dimension_values={
            "region": column("SELECT DISTINCT region FROM customers ORDER BY 1"),
            "product": column("SELECT product_name FROM products ORDER BY 1"),
            "category": column("SELECT DISTINCT category FROM products ORDER BY 1"),
        },
        version=dataset.version,
        currency=dataset.currency,
        region_word=dataset.region_word,
    )
