"""Load all lines into PostgreSQL in one transaction: everything is replaced, or nothing."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import pandas as pd
import psycopg

from analytics.ingestion.classify import FLAGS, STATUSES

ENV_FILE = Path(__file__).resolve().parents[2] / "infra" / ".env"
RAW = ["sheet_id", "source_row", "invoice", "stock_code", "description", "quantity", "invoiced_at",
       "unit_price", "customer_id", "country"]
STATUS = ["sheet_id", "source_row", "status", "item_type", "copy_of_row", *FLAGS]

SCHEMA = f"""
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE TABLE IF NOT EXISTS raw.source_file (
    sha256 text PRIMARY KEY, title text NOT NULL, doi text NOT NULL, licence text NOT NULL,
    line_count integer NOT NULL, loaded_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS raw.invoice_line (
    sheet_id smallint NOT NULL, source_row integer NOT NULL, invoice text NOT NULL, stock_code text NOT NULL,
    description text, quantity integer NOT NULL, invoiced_at timestamp NOT NULL, unit_price numeric(12,3) NOT NULL,
    customer_id text, country text NOT NULL, PRIMARY KEY (sheet_id, source_row));
CREATE TABLE IF NOT EXISTS staging.line_status (
    sheet_id smallint NOT NULL, source_row integer NOT NULL,
    status text NOT NULL CHECK (status IN ({", ".join(f"'{name}'" for name in STATUSES)})),
    item_type text NOT NULL CHECK (item_type IN ('merchandise', 'charge', 'uncertain')),
    copy_of_row integer CHECK ((copy_of_row IS NOT NULL) = (status = 'overlap_copy')),
    {", ".join(f"{name} boolean NOT NULL" for name in FLAGS)},
    PRIMARY KEY (sheet_id, source_row),
    FOREIGN KEY (sheet_id, source_row) REFERENCES raw.invoice_line (sheet_id, source_row));
"""


class LoadError(Exception):
    """The database does not hold what was sent to it. The transaction was undone."""


def settings() -> dict[str, str]:
    """Database settings from infra/.env. Environment variables win."""
    found = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and not name.startswith("#"):
                found[name.strip()] = value.strip()
    found.update({name: value for name, value in os.environ.items() if name.startswith("POSTGRES_")})
    if not found.get("POSTGRES_PASSWORD"):
        raise LoadError("No database password. Run infra/setup.sh first.")
    return found


def connect(reader: bool = False) -> psycopg.Connection:
    """Connect as the owner of the data, or as the user who can only read the finished tables."""
    found = settings()
    user = "datapilot_reader" if reader else found.get("POSTGRES_USER", "datapilot_etl")
    return psycopg.connect(
        host="127.0.0.1", port=found.get("POSTGRES_PORT", "5433"), dbname=found.get("POSTGRES_DB", "datapilot"),
        user=user, password=found["POSTGRES_READER_PASSWORD" if reader else "POSTGRES_PASSWORD"], connect_timeout=10)


def load(conn: psycopg.Connection, lines: pd.DataFrame, source: dict) -> dict[str, int]:
    """Replace the tables and compare them with ``lines`` before anything is kept."""
    with conn.transaction(), conn.cursor() as cursor:
        cursor.execute(SCHEMA)
        cursor.execute("TRUNCATE staging.line_status, raw.invoice_line, raw.source_file")
        cursor.execute("INSERT INTO raw.source_file (sha256, title, doi, licence, line_count) VALUES (%s, %s, %s, %s, %s)",
                       (source["sha256"], source["title"], source["doi"], source["licence"], len(lines)))
        prices = {milli: Decimal(milli).scaleb(-3) for milli in lines["price_milli"].unique().tolist()}
        _copy(cursor, "raw.invoice_line", RAW, lines.assign(unit_price=lines["price_milli"].map(prices)))
        _copy(cursor, "staging.line_status", STATUS, lines)
        _compare(cursor, lines)
    with conn.transaction():
        conn.execute("ANALYZE raw.invoice_line")
        conn.execute("ANALYZE staging.line_status")
    return {"raw.invoice_line": len(lines), "staging.line_status": len(lines)}


def _copy(cursor: psycopg.Cursor, table: str, columns: list[str], lines: pd.DataFrame) -> None:
    values = lines[columns].astype(object)
    values = values.where(values.notna(), None)
    with cursor.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in values.itertuples(index=False, name=None):
            copy.write_row(row)


def _compare(cursor: psycopg.Cursor, lines: pd.DataFrame) -> None:
    """Counts, units and money per status and type, calculated separately by PostgreSQL."""
    cursor.execute("""
        SELECT s.status, s.item_type, count(*), sum(r.quantity), sum(r.quantity * r.unit_price)
        FROM raw.invoice_line r JOIN staging.line_status s USING (sheet_id, source_row) GROUP BY 1, 2""")
    stored = {(status, kind): (count, int(units), value) for status, kind, count, units, value in cursor}
    sent = {key: (len(rows), int(rows["quantity"].sum()), Decimal(int(rows["value_milli"].sum())).scaleb(-3))
            for key, rows in lines.groupby(["status", "item_type"])}
    if stored != sent:
        raise LoadError("The totals in the database differ from the workbook. Nothing was changed.")
