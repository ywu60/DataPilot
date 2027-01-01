"""A new, empty database for a test, so the real one is never touched."""

from __future__ import annotations

import contextlib
import os

import psycopg
import pytest

from analytics.ingestion import load as loading


@contextlib.contextmanager
def temporary_database(suffix: str):
    """Create a database, point POSTGRES_DB to it, and remove it at the end."""
    try:
        admin = loading.connect()
    except (loading.LoadError, psycopg.Error) as error:
        if os.environ.get("REQUIRE_DATABASE"):
            raise
        pytest.skip(f"no database: {error}")
    admin.autocommit = True
    name, before = f"datapilot_test_{os.getpid()}_{suffix}", os.environ.get("POSTGRES_DB")
    admin.execute(f"CREATE DATABASE {name}")
    os.environ["POSTGRES_DB"] = name
    try:
        with loading.connect() as conn:
            yield conn
    finally:
        if before is None:
            del os.environ["POSTGRES_DB"]
        else:
            os.environ["POSTGRES_DB"] = before
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


@pytest.fixture
def database():
    with temporary_database("load") as conn:
        yield conn
