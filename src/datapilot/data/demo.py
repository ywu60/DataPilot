"""Seeded synthetic retail dataset for demonstrations and evaluation.

It shares the schema and gross-sales metric of the small fixture but holds two
years of orders. Three patterns are planted so analyses have something to find:

* the West region loses more than half its orders in 2025-Q4;
* unit prices rise 5% on 2025-01-01;
* the Desk Lamp is discontinued after 2025-09-30.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from typing import Any

from datapilot.data.fixture import DDL

DEMO_ID = "retail-demo"
DEMO_VERSION = "1.0.0"  # bump whenever generated rows change
DEMO_SEED = 20251231
FIRST_DATE = date(2024, 1, 1)
LAST_DATE = date(2025, 12, 31)

_REGIONS = ("North", "South", "East", "West", "Central")
_CUSTOMERS = 100
# product_id, name, category, 2024 price in cents
_PRODUCTS = (
    (1, "Notebook", "Stationery", 500),
    (2, "Pen Set", "Stationery", 900),
    (3, "Planner", "Stationery", 1800),
    (4, "Backpack", "Accessories", 4000),
    (5, "Water Bottle", "Accessories", 1500),
    (6, "Laptop Sleeve", "Accessories", 2500),
    (7, "Desk Chair", "Furniture", 15000),
    (8, "Desk Lamp", "Furniture", 3500),
    (9, "Bookshelf", "Furniture", 9000),
    (10, "Keyboard", "Electronics", 6000),
    (11, "Headphones", "Electronics", 8000),
    (12, "Webcam", "Electronics", 5500),
)


def generate_rows(seed: int = DEMO_SEED) -> dict[str, list[tuple[Any, ...]]]:
    """Generate all rows; the same seed always gives the same rows."""
    rng = random.Random(seed)

    def below(limit: int) -> int:
        # random() is stable across Python versions; helpers such as choice() may not be.
        return int(rng.random() * limit)

    customers = [
        (i, f"Customer {i:03d}", _REGIONS[(i - 1) % len(_REGIONS)])
        for i in range(1, _CUSTOMERS + 1)
    ]
    orders: list[tuple[Any, ...]] = []
    items: list[tuple[Any, ...]] = []
    day = FIRST_DATE
    while day <= LAST_DATE:
        for _ in range(2 + below(4)):
            customer_id, _, region = customers[below(_CUSTOMERS)]
            if region == "West" and day >= date(2025, 10, 1) and rng.random() < 0.6:
                continue
            order_id = len(orders) + 1
            orders.append((order_id, customer_id, day.isoformat()))
            for line_number in range(1, 2 + below(3)):
                product_id, name, _, price = _PRODUCTS[below(len(_PRODUCTS))]
                if name == "Desk Lamp" and day > date(2025, 9, 30):
                    product_id, _, _, price = _PRODUCTS[0]
                if day.year >= 2025:
                    price = price * 105 // 100
                items.append((order_id, line_number, product_id, 1 + below(4), price))
        day += timedelta(days=1)
    return {
        "customers": customers,
        "products": [product[:3] for product in _PRODUCTS],
        "orders": orders,
        "order_items": items,
    }


def build_demo() -> sqlite3.Connection:
    """Return the demo dataset as a new read-only in-memory database."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        rows = generate_rows()
        with conn:
            for table, ddl in DDL.items():
                conn.execute(ddl)
                placeholders = ", ".join("?" * len(rows[table][0]))
                conn.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows[table])
        conn.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        conn.close()
        raise
    return conn
