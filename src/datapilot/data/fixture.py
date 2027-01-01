"""Small, hand-checkable retail fixture held in an in-memory SQLite database.

Rows are written out explicitly rather than drawn from a random seed, so every
reference answer can be verified with pencil and paper. All data is synthetic.
See docs/DATA_DICTIONARY.md for column meanings and worked totals.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

DATASET_ID = "retail-fixture"
DATA_VERSION = "1.0.0"  # bump whenever ROWS changes
SCHEMA_VERSION = "1.0.0"  # bump whenever DDL changes

# Parents precede children so foreign keys hold during loading.
DDL: dict[str, str] = {
    "customers": """
        CREATE TABLE customers (
            customer_id   INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL,
            region        TEXT NOT NULL
        )""",
    "products": """
        CREATE TABLE products (
            product_id   INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL UNIQUE,
            category     TEXT NOT NULL
        )""",
    # "IS" (not "=") rejects unparseable dates, for which date() is NULL. The
    # '+0 days' modifier makes older SQLite versions reject dates like 2025-02-30.
    "orders": """
        CREATE TABLE orders (
            order_id    INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers (customer_id),
            order_date  TEXT NOT NULL CHECK (order_date IS date(order_date, '+0 days'))
        )""",
    "order_items": """
        CREATE TABLE order_items (
            order_id         INTEGER NOT NULL REFERENCES orders (order_id),
            line_number      INTEGER NOT NULL,
            product_id       INTEGER NOT NULL REFERENCES products (product_id),
            quantity         INTEGER NOT NULL
                CHECK (typeof(quantity) = 'integer' AND quantity > 0),
            unit_price_cents INTEGER NOT NULL
                CHECK (typeof(unit_price_cents) = 'integer' AND unit_price_cents >= 0),
            PRIMARY KEY (order_id, line_number)
        )""",
}

ROWS: dict[str, tuple[tuple[Any, ...], ...]] = {
    "customers": (
        (1, "Customer A", "North"),
        (2, "Customer B", "North"),
        (3, "Customer C", "South"),
        (4, "Customer D", "West"),
        (5, "Customer E", "East"),  # first purchase is in Q4: zero prior quarter
        (6, "Customer F", "Central"),  # never orders: no-sale region
    ),
    "products": (
        (1, "Notebook", "Stationery"),
        (2, "Backpack", "Accessories"),
        (3, "Desk Chair", "Furniture"),
        (4, "Desk Lamp", "Furniture"),  # never sold: no-sale product
    ),
    "orders": (
        (100, 1, "2025-06-30"),  # day before Q3: excluded from both quarters
        (101, 1, "2025-07-01"),  # first day of Q3
        (102, 3, "2025-08-15"),
        (103, 4, "2025-09-30"),  # last day of Q3
        (104, 2, "2025-09-10"),
        (105, 1, "2025-10-01"),  # first day of Q4
        (106, 3, "2025-11-20"),
        (107, 5, "2025-12-31"),  # last day of Q4
        (108, 4, "2025-12-05"),
        (109, 4, "2026-01-01"),  # day after Q4: excluded from both quarters
    ),
    "order_items": (
        # order_id, line_number, product_id, quantity, unit_price_cents
        (100, 1, 2, 1, 4000),
        (101, 1, 1, 10, 500),
        (101, 2, 2, 2, 4000),
        (102, 1, 3, 1, 15000),
        (102, 2, 1, 4, 500),
        (103, 1, 2, 3, 4000),
        (104, 1, 1, 6, 500),
        (105, 1, 3, 2, 14500),
        (106, 1, 1, 10, 550),
        (107, 1, 2, 1, 4200),
        (107, 2, 1, 2, 550),
        (108, 1, 2, 2, 4200),
        (109, 1, 3, 1, 14500),
    ),
}

METRICS: dict[str, dict[str, str]] = {
    "gross_sales": {
        "definition": "SUM(order_items.quantity * order_items.unit_price_cents)",
        "unit": "USD cents (integer)",
        "date_column": "orders.order_date",
        "exclusions": (
            "Taxes, refunds, discounts and shipping are not modelled; "
            "this is not net revenue."
        ),
    }
}


def build_fixture() -> sqlite3.Connection:
    """Return a new in-memory fixture database, switched to read-only use.

    Nothing is written to disk. ``query_only`` guards against accidental writes
    by trusted code; it is not the security boundary for untrusted SQL.
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            for table, ddl in DDL.items():
                conn.execute(ddl)
                rows = ROWS[table]
                placeholders = ", ".join("?" * len(rows[0]))
                conn.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
        conn.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def normalized_rows(conn: sqlite3.Connection) -> dict[str, list[list[Any]]]:
    """Return every table's rows in primary-key order."""
    return {
        # The first two columns cover the primary key of every fixture table.
        table: [list(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]
        for table in DDL
    }


def data_digest(conn: sqlite3.Connection) -> str:
    """SHA-256 of the normalized rows, independent of SQLite's file format."""
    payload = json.dumps(normalized_rows(conn), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def schema_manifest(conn: sqlite3.Connection) -> dict[str, Any]:
    """Describe the fixture, reading the structure from the live database."""
    tables: dict[str, Any] = {}
    for table in DDL:
        columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
        foreign_keys = conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
        key_columns = sorted((c for c in columns if c[5]), key=lambda c: c[5])
        tables[table] = {
            "row_count": conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
            "columns": [{"name": c[1], "type": c[2]} for c in columns],
            "primary_key": [c[1] for c in key_columns],
            "foreign_keys": sorted(
                ({"column": fk[3], "references": f"{fk[2]}.{fk[4]}"} for fk in foreign_keys),
                key=lambda fk: fk["column"],
            ),
        }
    return {
        "dataset_id": DATASET_ID,
        "data_version": DATA_VERSION,
        "schema_version": SCHEMA_VERSION,
        "data_sha256": data_digest(conn),
        "metrics": METRICS,
        "tables": tables,
    }
