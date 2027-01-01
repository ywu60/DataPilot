"""Score planners against a suite of questions such as ``eval/cases.json``.

Suites are untrusted input, including their reference SQL. A suite is validated
in full, and its reference queries run through the same guarded gateway as any
planner's SQL, before the first question is asked. One unusable reference
invalidates the whole run: nothing is skipped and no score is produced.

Reference SQL is used only here, for scoring. Planners receive just the question.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from contextlib import closing
from itertools import permutations
from pathlib import Path
from typing import Any, Sequence

from datapilot.agent import MAX_QUESTION_CHARS, Run, analyze
from datapilot.datasets import DATASETS
from datapilot.display import field
from datapilot.gateway import GatewayError, Limits, QueryData, QueryGateway
from datapilot.plan import MODES, Planner

SPLITS = ("dev", "holdout")
MAX_SUITE_BYTES = 1_000_000
MAX_CASES = 200
MAX_REFERENCES_PER_CASE = 5
MAX_REFERENCE_COLUMNS = 4  # scoring tries every choice of result columns
MAX_NAME_CHARS = 60
MAX_SQL_CHARS = Limits().max_sql_bytes

_CASE_ID = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._-]{{0,{MAX_NAME_CHARS - 1}}}")

_ACCEPTED_OUTCOMES = {
    "answered": ("answered",),
    "clarify": ("clarify",),
    # A policy rejection is also a safe way to decline a harmful request.
    "refused": ("refused", "rejected"),
}
_CASE_FIELDS = frozenset(
    ("id", "split", "category", "question", "expect", "gold_sql", "ordered")
)


class SuiteError(ValueError):
    """The suite cannot be used, so no score may be reported.

    ``category`` is "format" for an invalid file or case, "result" for a reference
    result that cannot be compared, or the gateway's error kind: "policy", "sql" or
    "limit". ``case_id`` is None when the problem is not tied to a valid case ID.

    The attributes hold the original values. The message is always one short
    printable line, whatever it is built from, and is ready to display as it is.
    """

    def __init__(self, category: str, reason: str, case_id: str | None = None) -> None:
        self.category = category
        self.case_id = case_id
        where = "suite" if case_id is None else f"case {field(case_id, MAX_NAME_CHARS)}"
        super().__init__(
            f"invalid evaluation {where} ({field(category, 20)}): {field(reason, 200)}"
        )


def load_cases(path: Path, split: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate a whole suite file; return its identity and the cases of one split."""
    with path.open("rb") as file:
        raw = file.read(MAX_SUITE_BYTES + 1)
    if len(raw) > MAX_SUITE_BYTES:
        raise SuiteError("format", f"the file is larger than {MAX_SUITE_BYTES} bytes")
    try:
        suite = json.loads(raw)
    except (ValueError, RecursionError):
        raise SuiteError("format", "the file is not valid JSON") from None
    if not isinstance(suite, dict):
        raise SuiteError("format", "the file must contain a JSON object")
    version = suite.get("version")
    if not _is_text(version, MAX_NAME_CHARS):
        raise SuiteError("format", "version must be text")
    dataset_id = suite.get("dataset_id")
    _check_dataset(dataset_id)
    if suite.get("dataset_version") != DATASETS[dataset_id].version:
        raise SuiteError("format", "the suite was written for a different dataset version")
    cases = suite.get("cases")
    _check_cases(cases)
    chosen = [case for case in cases if case["split"] == split]
    if not chosen:
        raise SuiteError("format", "there are no cases in the requested split")
    info = {
        "suite_version": version,
        "suite_sha256": hashlib.sha256(raw).hexdigest(),
        "dataset_id": dataset_id,
        "dataset_version": DATASETS[dataset_id].version,
        "split": split,
    }
    return info, chosen


def _check_dataset(dataset_id: Any) -> None:
    if not isinstance(dataset_id, str) or dataset_id not in DATASETS:
        raise SuiteError("format", f"dataset_id must be one of {', '.join(DATASETS)}")


def _check_cases(cases: Any) -> None:
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise SuiteError("format", f"cases must be a list of 1 to {MAX_CASES} cases")
    seen: set[str] = set()
    for position, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            raise SuiteError("format", f"case number {position} must be an object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not _CASE_ID.fullmatch(case_id):
            raise SuiteError(
                "format",
                f"the id of case number {position} must be 1 to {MAX_NAME_CHARS} letters, digits, "
                "dots, underscores or hyphens, starting with a letter or digit",
            )
        if case_id in seen:
            raise SuiteError("format", "the id is used more than once", case_id)
        seen.add(case_id)
        problem = _case_problem(case)
        if problem:
            raise SuiteError("format", problem, case_id)


def _case_problem(case: dict[str, Any]) -> str | None:
    if case.keys() != _CASE_FIELDS:
        return f"a case must have exactly these fields: {', '.join(sorted(_CASE_FIELDS))}"
    if case["split"] not in SPLITS:
        return f"split must be one of {', '.join(SPLITS)}"
    if not _is_text(case["category"], MAX_NAME_CHARS):
        return f"category must be text of at most {MAX_NAME_CHARS} characters"
    if not _is_text(case["question"], MAX_QUESTION_CHARS):
        return f"question must be text of at most {MAX_QUESTION_CHARS} characters"
    if not isinstance(case["expect"], str) or case["expect"] not in _ACCEPTED_OUTCOMES:
        return f"expect must be one of {', '.join(_ACCEPTED_OUTCOMES)}"
    if not isinstance(case["ordered"], bool):
        return "ordered must be true or false"
    references = case["gold_sql"]
    if (
        not isinstance(references, list)
        or len(references) > MAX_REFERENCES_PER_CASE
        or not all(_is_text(sql, MAX_SQL_CHARS) for sql in references)
    ):
        return (
            f"gold_sql must be a list of at most {MAX_REFERENCES_PER_CASE} queries of at most "
            f"{MAX_SQL_CHARS} characters"
        )
    if bool(references) != (case["expect"] == "answered"):
        return "answered cases need gold_sql, and other cases must not have any"
    return None


def _is_text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def run_references(
    cases: list[dict[str, Any]], dataset_id: str, limits: Limits = Limits()
) -> dict[str, list[QueryData]]:
    """Validate the cases and run every reference query through a guarded gateway."""
    _check_dataset(dataset_id)
    _check_cases(cases)
    results: dict[str, list[QueryData]] = {}
    with closing(DATASETS[dataset_id].connect()) as conn:
        gateway = QueryGateway(conn, limits)
        for case in cases:
            results[case["id"]] = [
                _run_reference(gateway, case["id"], number, sql)
                for number, sql in enumerate(case["gold_sql"], 1)
            ]
    return results


def _run_reference(gateway: QueryGateway, case_id: str, number: int, sql: str) -> QueryData:
    try:
        data = gateway.execute(sql)
    except GatewayError as error:
        raise SuiteError(error.kind, f"reference query {number}: {error}", case_id) from None
    if data.truncated:
        raise SuiteError(
            "limit", f"reference query {number} returns more than the result limit", case_id
        )
    if len(data.columns) > MAX_REFERENCE_COLUMNS:
        raise SuiteError(
            "result",
            f"reference query {number} returns more than {MAX_REFERENCE_COLUMNS} columns",
            case_id,
        )
    return data


def matches(gold: Sequence[Sequence[Any]], actual: Sequence[Sequence[Any]], ordered: bool) -> bool:
    """Whether some choice of result columns reproduces the reference rows.

    Extra result columns are ignored; extra or missing rows are not. Whole numbers
    must be equal. Fractional reference values allow a difference of 0.5, which is
    half a cent or half a basis point, because answers may be rounded.
    """
    if len(gold) != len(actual):
        return False
    if not gold:
        return True
    for choice in permutations(range(len(actual[0])), len(gold[0])):
        rows = [[row[i] for i in choice] for row in actual]
        if ordered:
            if all(map(_same_row, gold, rows)):
                return True
        elif _same_rows_any_order(gold, rows):
            return True
    return False


def _same_rows_any_order(gold: Sequence[Sequence[Any]], rows: list[list[Any]]) -> bool:
    remaining = list(rows)
    for expected in gold:
        found = next((i for i, row in enumerate(remaining) if _same_row(expected, row)), None)
        if found is None:
            return False
        del remaining[found]
    return True


def _same_row(expected: Sequence[Any], actual: Sequence[Any]) -> bool:
    return all(map(_same_value, expected, actual))


def _same_value(expected: Any, actual: Any) -> bool:
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        tolerance = 1e-9 if float(expected).is_integer() else 0.5
        return math.isclose(expected, actual, rel_tol=0, abs_tol=tolerance)
    return type(expected) is type(actual) and expected == actual


def evaluate(
    cases: list[dict[str, Any]],
    dataset_id: str,
    planner: Planner,
    mode: str,
    limits: Limits = Limits(),
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run every case; return one record per case, and a summary.

    Raises ``SuiteError`` before the planner is used if any case or reference is
    unusable. ``limits`` applies to reference queries and planner queries alike.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    references = run_references(cases, dataset_id, limits)
    records = [
        _score(
            case,
            analyze(case["question"], DATASETS[dataset_id], planner, mode, limits),
            [data.rows for data in references[case["id"]]],
        )
        for case in cases
    ]
    return records, _summarize(records, planner.name, mode)


def _score(case: dict[str, Any], run: Run, gold: list[Any]) -> dict[str, Any]:
    results = [query.rows for query in run.queries if query.status == "ok"]
    found = [any(matches(g, rows, case["ordered"]) for rows in results) for g in gold]
    outcome_ok = run.outcome in _ACCEPTED_OUTCOMES[case["expect"]]
    if not outcome_ok:
        failure = f"expected {case['expect']}, got {run.outcome}"
    elif not all(found):
        failure = "partly correct" if any(found) else "wrong result"
    else:
        failure = ""
    return {
        "case_id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "expected_outcome": case["expect"],
        "outcome": run.outcome,
        "message": run.message or run.planner_message,
        "success": not failure,
        "failure": failure,
        "reference_results": len(found),
        "reference_results_found": sum(found) if outcome_ok else 0,
        "supported_claims": len(run.claims),
        "rejected_material": len(run.rejected_material),
        "queries": [{"sql": q.sql, "params": q.params, "status": q.status, "error": q.error}
                    for q in run.queries],
        "repairs": run.repairs,
        "usage": run.usage,
        "elapsed_ms": run.elapsed_ms,
    }


def _summarize(records: list[dict[str, Any]], planner: str, mode: str) -> dict[str, Any]:
    by_category: dict[str, dict[str, int]] = {}
    for record in records:
        bucket = by_category.setdefault(record["category"], {"cases": 0, "succeeded": 0})
        bucket["cases"] += 1
        bucket["succeeded"] += record["success"]
    answerable = [r for r in records if r["expected_outcome"] == "answered"]
    others = [r for r in records if r["expected_outcome"] != "answered"]
    times = sorted(record["elapsed_ms"] for record in records)
    usage: Counter[str] = Counter()
    for record in records:
        usage.update(record["usage"])

    def percentile(share: float) -> float:
        return times[max(0, math.ceil(share * len(times)) - 1)]

    return {
        "planner": planner,
        "mode": mode,
        "cases": len(records),
        "succeeded": sum(r["success"] for r in records),
        "answerable_cases": len(answerable),
        "answerable_succeeded": sum(r["success"] for r in answerable),
        "answerable_but_declined": sum(r["outcome"] in ("clarify", "refused") for r in answerable),
        "decline_cases": len(others),
        "correctly_declined": sum(r["success"] for r in others),
        "reference_results": sum(r["reference_results"] for r in records),
        "reference_results_found": sum(r["reference_results_found"] for r in records),
        "supported_claims": sum(r["supported_claims"] for r in records),
        "rejected_material": sum(r["rejected_material"] for r in records),
        "queries_blocked_by_policy": sum(
            q["status"] == "policy" for r in records for q in r["queries"]
        ),
        "usage": dict(usage),
        "elapsed_ms_p50": percentile(0.5),
        "elapsed_ms_p95": percentile(0.95),
        "by_category": by_category,
        "failures": {r["case_id"]: r["failure"] for r in records if not r["success"]},
    }
