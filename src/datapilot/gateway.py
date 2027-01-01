"""Guarded, read-only execution of untrusted SQL.

Every query, whether written by a model or by our own templates, passes through
``QueryGateway``. Protection does not depend on the prompt:

* SQLite's own parser reports each table, column, function and operation to an
  authorizer, which allows only listed ones. Using the engine's parser means
  there is no second grammar that could disagree with what actually runs.
* The connection is ``query_only`` and holds a disposable in-memory database.
* Time, work, memory, row, text and expression limits bound each query.

This reduces risk for local synthetic data. It is not a security certification,
and queries run inside this process rather than in an isolated one.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Mapping

from datapilot.data.fixture import DDL

ALLOWED_TABLES = frozenset(DDL)
ALLOWED_FUNCTIONS = frozenset(
    "abs avg coalesce count date dense_rank first_value ifnull lag last_value lead length "
    "like lower max min nullif rank round row_number strftime substr sum total trim upper".split()
)

# SQLite applies this to the whole process, and it can only be lowered once set.
MEMORY_LIMIT_BYTES = 256 * 1024 * 1024

# Text literals and comments are skipped; what remains is checked for quoting
# characters. SQLite silently reads a misspelt "column" as a text value, which
# would give wrong answers rather than errors, so quoted names are refused.
_TOKENS = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?(?:\*/|\Z)|[\"`\[]", re.DOTALL)
_COMMENTS = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?(?:\*/|\Z))*", re.DOTALL)


class GatewayError(Exception):
    """A query that produced no result."""

    kind = "error"


class PolicyViolation(GatewayError):
    """The query asked for something that is not allowed. Never retry it."""

    kind = "policy"


class SqlError(GatewayError):
    """The query was permitted but invalid, for example a misspelt column."""

    kind = "sql"


class LimitExceeded(GatewayError):
    """The query used more time, work or memory than allowed."""

    kind = "limit"


@dataclass(frozen=True)
class Limits:
    timeout_seconds: float = 2.0
    max_steps: int = 20_000_000  # SQLite virtual-machine instructions
    max_rows: int = 200
    max_result_chars: int = 200_000
    max_value_bytes: int = 10_000
    max_sql_bytes: int = 10_000


@dataclass(frozen=True)
class QueryData:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    elapsed_ms: float


class QueryGateway:
    """Owns a database connection and runs one guarded query at a time."""

    _CHECK_INTERVAL = 1000

    def __init__(self, conn: sqlite3.Connection, limits: Limits = Limits()) -> None:
        if not hasattr(conn, "setlimit"):
            raise RuntimeError("The query gateway needs Python 3.11 or later for SQLite limits")
        self._conn = conn
        self._limits = limits
        self._denied: list[str] = []
        self._deadline = 0.0
        self._steps = 0

        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA temp_store = MEMORY")  # large sorts never reach the disk
        conn.execute(f"PRAGMA hard_heap_limit = {MEMORY_LIMIT_BYTES}")
        self._hidden_names = {
            row[0].lower() for row in conn.execute("SELECT name FROM sqlite_master")
        } | {row[0].lower() for row in conn.execute("PRAGMA module_list")}
        for limit, value in (
            (sqlite3.SQLITE_LIMIT_LENGTH, limits.max_value_bytes),
            (sqlite3.SQLITE_LIMIT_SQL_LENGTH, limits.max_sql_bytes),
            (sqlite3.SQLITE_LIMIT_COLUMN, 50),
            (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50),
            (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 10),
            (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 100),
            (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
        ):
            conn.setlimit(limit, value)
        conn.set_authorizer(self._authorize)
        conn.set_progress_handler(self._over_budget, self._CHECK_INTERVAL)

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> QueryData:
        """Run one SELECT and return its rows, or raise a ``GatewayError``."""
        _check_text(sql, self._limits.max_sql_bytes)
        self._denied.clear()
        self._steps = 0
        started = time.monotonic()
        self._deadline = started + self._limits.timeout_seconds
        try:
            cursor = self._conn.execute(sql, dict(params or {}))
            try:
                columns = tuple(description[0] for description in cursor.description or ())
                rows, truncated = self._fetch(cursor)
            finally:
                cursor.close()
        except MemoryError:
            raise LimitExceeded("the query needed too much memory") from None
        except (sqlite3.Error, sqlite3.Warning) as error:
            raise self._translate(error) from None
        if len(set(columns)) != len(columns):
            raise SqlError("result columns must have distinct names; add aliases")
        elapsed_ms = (time.monotonic() - started) * 1000
        return QueryData(columns, tuple(rows), truncated, round(elapsed_ms, 3))

    def _fetch(self, cursor: sqlite3.Cursor) -> tuple[list[tuple[Any, ...]], bool]:
        rows: list[tuple[Any, ...]] = []
        size = 0
        for row in cursor:
            size += sum(len(value) for value in row if isinstance(value, str))
            if len(rows) >= self._limits.max_rows or size > self._limits.max_result_chars:
                return rows, True
            for value in row:
                if isinstance(value, bytes) or (
                    isinstance(value, float) and not math.isfinite(value)
                ):
                    raise SqlError("results may contain only text, finite numbers and nulls")
            rows.append(tuple(row))
        return rows, False

    def _over_budget(self) -> int:
        self._steps += self._CHECK_INTERVAL
        return int(self._steps > self._limits.max_steps or time.monotonic() > self._deadline)

    def _authorize(
        self, action: int, arg1: str | None, arg2: str | None, _db: str | None, _source: str | None
    ) -> int:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and self._may_read((arg1 or "").lower(), arg2):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in ALLOWED_FUNCTIONS:
            return sqlite3.SQLITE_OK
        names = {
            sqlite3.SQLITE_READ: f"table {arg1}",
            sqlite3.SQLITE_FUNCTION: f"function {arg2}",
            sqlite3.SQLITE_RECURSIVE: "recursive queries",
        }
        self._denied.append(names.get(action, f"database operation {action}"))
        return sqlite3.SQLITE_DENY

    def _may_read(self, table: str, column: str | None) -> bool:
        if table in ALLOWED_TABLES:
            return True
        # For "COUNT(*) FROM some_cte" SQLite reports the CTE's name with no
        # column. Permit that only if the name cannot be a real or virtual table.
        return (
            not column
            and table not in self._hidden_names
            and not table.startswith(("sqlite_", "pragma_"))
            and not _is_built_in(table)
        )

    def _translate(self, error: Exception) -> GatewayError:
        message = str(error)
        if self._denied:
            return PolicyViolation(f"not allowed: {self._denied[0]}")
        if "one statement" in message:
            return PolicyViolation("only a single statement is allowed")
        if message == "interrupted":
            return LimitExceeded("the query exceeded its time or work limit")
        if "too big" in message or "out of memory" in message:
            return LimitExceeded("the query produced a value or result that is too large")
        return SqlError(message)


def _is_built_in(table: str) -> bool:
    """Whether an empty database already has a table of this name, such as ``json_each``.

    SQLite's own list of modules is not enough: newer versions add the JSON tables to it only
    after their first use. Anything other than a clear "no such table" counts as built in.
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute('SELECT 1 FROM "{}" LIMIT 0'.format(table.replace('"', '""')))
    except sqlite3.Error as error:
        return not str(error).startswith("no such table")
    finally:
        conn.close()
    return True


def _check_text(sql: str, max_bytes: int) -> None:
    try:
        size = len(sql.encode("utf-8"))
    except UnicodeEncodeError:
        raise PolicyViolation("the query is not valid text") from None
    if "\x00" in sql:
        raise PolicyViolation("the query is not valid text")
    if size > max_bytes:
        raise PolicyViolation(f"the query is longer than {max_bytes} bytes")
    # A friendlier early answer; the authorizer is what enforces read-only access.
    body = sql[_COMMENTS.match(sql).end():]  # type: ignore[union-attr]
    if not re.match(r"(?:SELECT|WITH)\b", body, re.IGNORECASE):
        raise PolicyViolation("only SELECT queries are allowed")
    if any(token[0] in "\"`[" for token in _TOKENS.findall(sql)):
        raise PolicyViolation("quoted identifiers are not allowed; use plain column names")
