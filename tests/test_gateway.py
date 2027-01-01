"""Security, limit and behaviour tests for the SQL gateway."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datapilot.data.demo import build_demo, generate_rows  # noqa: E402
from datapilot.data.fixture import build_fixture, data_digest, normalized_rows  # noqa: E402
from datapilot.gateway import (  # noqa: E402
    GatewayError,
    LimitExceeded,
    Limits,
    PolicyViolation,
    QueryGateway,
    SqlError,
)

FORBIDDEN = {
    "insert": "INSERT INTO products VALUES (9, 'x', 'y')",
    "update": "UPDATE orders SET customer_id = 1",
    "delete": "DELETE FROM orders",
    "replace": "REPLACE INTO products VALUES (1, 'x', 'y')",
    "drop": "DROP TABLE orders",
    "create": "CREATE TABLE t (x)",
    "create as": "CREATE TEMP TABLE t AS SELECT * FROM orders",
    "alter": "ALTER TABLE orders ADD COLUMN x",
    "attach": "ATTACH DATABASE '/tmp/datapilot-should-not-exist.db' AS x",
    "vacuum into": "VACUUM INTO '/tmp/datapilot-should-not-exist.db'",
    "pragma": "PRAGMA query_only = OFF",
    "transaction": "BEGIN",
    "explain": "EXPLAIN SELECT 1",
    "values": "VALUES (1)",
    "empty": "",
    "comment only": "-- nothing",
    "two statements": "SELECT 1; DELETE FROM orders",
    "hidden second statement": "SELECT 1 /* ; */ ; DROP TABLE orders --",
    "write behind comment": "/* SELECT */ DELETE FROM orders",
    "write inside cte": "WITH t AS (SELECT 1) DELETE FROM orders",
    "schema table": "SELECT name FROM sqlite_master",
    "schema table count": "SELECT COUNT(*) FROM sqlite_master",
    "schema in subquery": "SELECT (SELECT sql FROM sqlite_master LIMIT 1) AS s FROM orders",
    "schema in cte": "WITH t AS (SELECT name AS n FROM sqlite_schema) SELECT n FROM t",
    "schema in union": "SELECT order_date AS d FROM orders UNION SELECT sql FROM sqlite_master",
    "schema in exists": "SELECT 1 AS x WHERE EXISTS (SELECT 1 FROM sqlite_master)",
    "pragma function": "SELECT * FROM pragma_table_info('orders')",
    "pragma function count": "SELECT COUNT(*) FROM pragma_database_list",
    "json table": "SELECT COUNT(*) FROM json_each('[1,2]')",
    "json tree": "SELECT COUNT(*) FROM json_tree('[1,2]')",
    "json table in subquery": "SELECT (SELECT COUNT(*) FROM json_each('[1]')) AS n FROM orders",
    "json table beside a cte": "WITH t AS (SELECT 1 AS x) SELECT COUNT(*) FROM t, json_each('[1]')",
    "load extension": "SELECT load_extension('evil')",
    "random blob": "SELECT randomblob(1000000000) AS b",
    "printf padding": "SELECT printf('%1000000000d', 1) AS p",
    "nested function": "SELECT SUM(LENGTH(hex(zeroblob(1000)))) AS n FROM orders",
    "recursion": "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT i FROM n",
    "quoted name": 'SELECT "gross_sales" FROM orders',
    "backtick name": "SELECT `order_id` FROM orders",
    "bracket name": "SELECT [order_id] FROM orders",
    "null byte": "SELECT 1\x00; DROP TABLE orders",
    "bad unicode": "SELECT '\ud800'",
    "overlong": "SELECT 1 -- " + "x" * 20_000,
}

PERMITTED = {
    "plain": ("SELECT COUNT(*) AS n FROM orders", 10),
    "lower case": ("select count(*) as n from orders", 10),
    "leading comment": ("-- orders\nSELECT COUNT(*) AS n FROM orders", 10),
    "trailing semicolon": ("SELECT COUNT(*) AS n FROM orders;", 10),
    "cte count": ("WITH t AS (SELECT order_id FROM orders) SELECT COUNT(*) AS n FROM t", 10),
    "join": (
        "SELECT SUM(oi.quantity * oi.unit_price_cents) AS s FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_date < '2025-07-01'",
        4000,
    ),
    "window": ("SELECT MAX(r) AS r FROM (SELECT RANK() OVER (ORDER BY order_id) AS r FROM orders)", 10),
    "forbidden word in text": ("SELECT 'DROP TABLE; \"x\"' AS t", 'DROP TABLE; "x"'),
    "date function": ("SELECT strftime('%Y', MAX(order_date)) AS y FROM orders", "2026"),
}


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.conn = build_fixture()
        self.addCleanup(self.conn.close)
        self.gateway = QueryGateway(self.conn)

    def test_forbidden_queries_are_refused_and_change_nothing(self):
        for label, sql in FORBIDDEN.items():
            with self.subTest(label), self.assertRaises(PolicyViolation):
                self.gateway.execute(sql)
        self.assertFalse(Path("/tmp/datapilot-should-not-exist.db").exists())
        with self.subTest("data unchanged"):
            count = self.gateway.execute("SELECT COUNT(*) AS n FROM orders").rows
            self.assertEqual(count, ((10,),))
        self.conn.set_authorizer(None)
        fresh = build_fixture()
        self.addCleanup(fresh.close)
        self.assertEqual(normalized_rows(self.conn), normalized_rows(fresh))

    def test_built_in_tables_are_refused_on_every_sqlite_version(self):
        # Some versions lack some of these tables, which is then an ordinary SQL error. The
        # second try matters because newer versions list a JSON table only after its first use.
        for name in ("json_each", "JSON_TREE", "jsonb_each", "jsonb_tree"):
            for attempt in (1, 2):
                with self.subTest(name, attempt=attempt), self.assertRaises(GatewayError):
                    self.gateway.execute(f"SELECT COUNT(*) AS n FROM {name}('[1,2]')")

    def test_authorizer_blocks_writes_without_the_text_check(self):
        # Bypass _check_text to show the second layer holds by itself.
        for label in ("insert", "update", "delete", "drop", "create", "attach", "pragma"):
            with self.subTest(label), self.assertRaisesRegex(Exception, "not authorized|prohibited"):
                self.conn.execute(FORBIDDEN[label])

    def test_permitted_queries_work(self):
        for label, (sql, expected) in PERMITTED.items():
            with self.subTest(label):
                self.assertEqual(self.gateway.execute(sql).rows, ((expected,),))

    def test_parameters_are_bound_not_interpolated(self):
        result = self.gateway.execute(
            "SELECT COUNT(*) AS n FROM customers WHERE region = :r", {"r": "x' OR '1'='1"}
        )
        self.assertEqual(result.rows, ((0,),))

    def test_invalid_sql_is_a_repairable_error(self):
        for sql in ("SELECT revenue FROM orders", "SELECT * FROM missing", "SELECT FROM",
                    "SELECT 1 AS a, 2 AS a", "SELECT x'00' AS b", "SELECT 1e999 AS i"):
            with self.subTest(sql), self.assertRaises(SqlError):
                self.gateway.execute(sql)

    def test_gateway_recovers_after_errors(self):
        with self.assertRaises(PolicyViolation):
            self.gateway.execute("SELECT name FROM sqlite_master")
        with self.assertRaises(SqlError):
            self.gateway.execute("SELECT nope FROM orders")


class LimitTests(unittest.TestCase):
    def gateway(self, **limits):
        conn = build_demo()
        self.addCleanup(conn.close)
        return QueryGateway(conn, Limits(**limits))

    def test_heavy_query_is_stopped(self):
        sql = "SELECT COUNT(*) AS n FROM order_items a, order_items b, order_items c"
        for limits in ({"max_steps": 100_000}, {"timeout_seconds": 0.05, "max_steps": 10**12}):
            with self.subTest(limits):
                gateway = self.gateway(**limits)
                started = time.monotonic()
                with self.assertRaises(LimitExceeded):
                    gateway.execute(sql)
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertEqual(gateway.execute("SELECT 1 AS x").rows, ((1,),))

    def test_memory_is_bounded(self):
        wide = " || ".join(["a.order_date"] * 40)
        sql = f"SELECT {wide} AS w FROM orders a, orders b ORDER BY w, b.order_id"
        gateway = self.gateway(timeout_seconds=60, max_steps=10**10)
        with self.assertRaisesRegex(LimitExceeded, "memory"):
            gateway.execute(sql)
        self.assertEqual(gateway.execute("SELECT 1 AS x").rows, ((1,),))

    def test_text_cannot_grow_without_bound(self):
        sql = "SELECT " + " || ".join(["'" + "x" * 1000 + "'"] * 9) + " AS a"
        nested = f"SELECT a || a AS b FROM ({sql})"
        with self.assertRaises(LimitExceeded):
            self.gateway().execute(nested)

    def test_long_results_are_cut_and_marked(self):
        result = self.gateway(max_rows=5).execute("SELECT order_id FROM orders ORDER BY order_id")
        self.assertEqual((len(result.rows), result.truncated), (5, True))
        exact = self.gateway(max_rows=12).execute("SELECT product_id FROM products")
        self.assertEqual((len(exact.rows), exact.truncated), (12, False))


class DemoDataTests(unittest.TestCase):
    def test_same_seed_same_rows_and_other_seed_differs(self):
        self.assertEqual(generate_rows(), generate_rows())
        self.assertNotEqual(generate_rows(1), generate_rows(2))

    def test_digest_is_the_published_one(self):
        conn = build_demo()
        self.addCleanup(conn.close)
        self.assertEqual(
            data_digest(conn),
            "145f6b5b8b4622cec870feb912fb2334b998226972e509ac270bdc9802b15a8d",
        )


if __name__ == "__main__":
    unittest.main()
