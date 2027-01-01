"""The bounded analysis workflow: plan, execute, check, summarize from evidence."""

from __future__ import annotations

import json
import time
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Any

from datapilot.breakdown import breakdown_error, breakdown_queries
from datapilot.compare import comparison_queries, reconciliation_error
from datapilot.datasets import Context, Dataset, load_context
from datapilot.evidence import Claim, EvidenceError, check_shares, summarize
from datapilot.gateway import GatewayError, Limits, QueryGateway
from datapilot.plan import (
    MODES,
    Ask,
    BreakdownStep,
    CompareStep,
    ComparisonMeaning,
    Meaning,
    MetricMeaning,
    Period,
    PlanError,
    Planner,
    QueryRecord,
    RejectedMaterial,
    ShareMeaning,
    ShareStep,
    SqlStep,
    Understanding,
)
from datapilot.share import share_query

TRACE_VERSION = 7  # 1 allowed summaries written by planners; 2 had no interpretation; 3 no conversation; 4 no model
# understanding; 5 did not say what the latest reply settled; 6 had gross sales and US dollars only, and no notes on the data
MAX_QUESTION_CHARS = 1000
MAX_REPAIRS = 2  # per run, not per step


class ModelError(RuntimeError):
    """The language model could not be reached or gave an unusable reply.

    ``reply`` is that reply, if there was one. It is kept for the trace only.
    """

    def __init__(self, message: str, reply: str = "") -> None:
        super().__init__(message)
        self.reply = reply


@dataclass(frozen=True)
class Turn:
    """One clarifying question and the user's reply to it."""

    asked: str
    reply: str
    asked_by: str = "model"  # "check" if our own checks asked, or "answer" if the reply follows an answer
    understood: Understanding | None = None  # what the model had understood when it was asked


@dataclass
class Run:
    """A complete, serializable trace of one question."""

    run_id: str
    question: str
    dataset_id: str
    dataset_version: str
    planner: str
    mode: str
    # answered | clarify | refused | rejected (by policy) | failed
    outcome: str = "failed"
    message: str = ""  # written by this program
    planner_message: str = ""  # the planner's question or reason; not verified
    assumptions: tuple[str, ...] = ()  # the planner's; not verified
    queries: list[QueryRecord] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    limitations: tuple[str, ...] = ()
    rejected_material: tuple[RejectedMaterial, ...] = ()  # diagnostics only
    checks: list[str] = field(default_factory=list)
    repairs: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    elapsed_ms: float = 0.0
    trace_version: int = TRACE_VERSION
    interpretation: tuple[str, ...] = ()  # how this program read the question; not model text
    ask: Ask | None = None  # the detail that our own clarifying question is about
    understood: Understanding | None = None  # what the model understood; not verified
    decided_by: str = ""  # "model", or "check" if our own checks stopped the model's plan
    # ``question`` is always the user's first message. These are the later ones, in order.
    conversation: tuple[Turn, ...] = ()
    conversation_usage: dict[str, int] = field(default_factory=dict)  # all its turns together
    currency: str = "USD"
    synthetic: bool = True
    data_notes: tuple[str, ...] = ()  # about the dataset, such as what its import left out

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON types only; dates become text such as 2025-10-01."""
        return json.loads(json.dumps(asdict(self), default=str))


class _Stop(Exception):
    """End the run early with an outcome and an explanation."""

    def __init__(self, outcome: str, message: str) -> None:
        super().__init__(message)
        self.outcome = outcome


def analyze(
    question: str,
    dataset: Dataset,
    planner: Planner,
    mode: str = "agent",
    limits: Limits | None = None,
    turns: tuple[Turn, ...] = (),
    earlier: Any = None,
) -> Run:
    """Answer one question. Expected failures are recorded in the run, not raised.

    ``turns`` are our earlier questions and the user's replies, for a planner that ``converses``.
    With ``earlier``, the question that was answered last, the latest turn is a follow-up in rules mode.
    ``direct`` mode is the baseline: one SQL query, no tools and no repair.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    question = question.strip()
    if not question or len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"the question must have 1 to {MAX_QUESTION_CHARS} characters")

    run = Run(uuid.uuid4().hex[:12], question, dataset.dataset_id, dataset.version,
              planner.name, mode, conversation=turns, currency=dataset.currency,
              synthetic=dataset.synthetic, data_notes=dataset.notes)
    started = time.monotonic()
    try:
        with closing(dataset.connect()) as conn:
            context = load_context(dataset, conn)
            if earlier is not None:
                plan = planner.follow_up(turns[-1].reply, earlier, context, mode)
            else:
                plan = planner.plan(question, context, mode, *([turns] if turns else []))
            run.assumptions, run.interpretation = plan.assumptions, plan.notes
            run.understood, run.decided_by = plan.understood, plan.decided_by
            run.rejected_material = plan.rejected
            if plan.action != "analyze":
                run.planner_message, run.ask = plan.message, plan.ask
                raise _Stop("clarify" if plan.action == "clarify" else "refused", "")
            gateway = QueryGateway(conn, limits or dataset.limits)
            for step in plan.steps:
                if isinstance(step, SqlStep):
                    _run_sql(run, gateway, planner, context, step)
                elif isinstance(step, ShareStep):
                    _run_share(run, gateway, step)
                elif isinstance(step, BreakdownStep):
                    _run_breakdown(run, gateway, context, step)
                else:
                    _run_comparison(run, gateway, step)
            _conclude(run)
            run.limitations += _not_covered(run, context)
    except _Stop as stop:
        run.outcome, run.message = stop.outcome, str(stop)
    except PlanError as error:
        run.message = f"The planner proposed an invalid plan: {error}"
        run.rejected_material = error.rejected
    except ModelError as error:
        run.message = f"The language model failed: {error}"
        if error.reply:
            run.rejected_material = (
                RejectedMaterial(error.reply[:500], "this model reply could not be used"),
            )
    finally:
        run.usage = planner.usage()
        run.elapsed_ms = round((time.monotonic() - started) * 1000, 3)
    return run


def _execute(
    run: Run,
    gateway: QueryGateway,
    note: str,
    sql: str,
    params: dict[str, Any],
    meaning: Meaning | None,
) -> QueryRecord:
    query_id = f"Q{len(run.queries) + 1}"
    try:
        data = gateway.execute(sql, params)
    except GatewayError as error:
        record = QueryRecord(query_id, sql, params, error.kind, error=str(error), note=note,
                             meaning=meaning, currency=run.currency)
    else:
        record = QueryRecord(query_id, sql, params, "ok", data.columns, data.rows,
                             data.truncated, data.elapsed_ms, note=note, meaning=meaning,
                             currency=run.currency)
    run.queries.append(record)
    if record.status == "policy":
        raise _Stop("rejected", f"{query_id} was blocked by the query policy: {record.error}.")
    if record.status == "limit":
        raise _Stop("failed", f"{query_id} was stopped: {record.error}.")
    return record


def _run_sql(
    run: Run, gateway: QueryGateway, planner: Planner, context: Any, step: SqlStep
) -> None:
    record = _execute(run, gateway, step.note, step.sql, {}, step.meaning)
    while record.status == "sql":
        fixed = None
        if run.mode == "agent" and run.repairs < MAX_REPAIRS:
            run.repairs += 1
            fixed = planner.repair(
                run.question, context, SqlStep(step.note, record.sql), record.error
            )
        if fixed is None:
            raise _Stop("failed", f"{record.query_id} is not valid: {record.error}.")
        # Repaired SQL is the planner's, so it no longer has a meaning we can vouch for.
        record = _execute(run, gateway, step.note, fixed, {}, None)


def _run_comparison(run: Run, gateway: QueryGateway, step: CompareStep) -> None:
    overall, *grouped = [
        _execute(run, gateway, step.note, sql, params, meaning)
        for meaning, sql, params in comparison_queries(step)
    ]
    for record in (overall, *grouped):
        if record.status != "ok":
            raise _Stop("failed", f"{record.query_id} failed: {record.error}.")
    for record in grouped:
        error = reconciliation_error(overall, record)
        if error:
            raise _Stop("failed", f"{error}.")
        run.checks.append(f"{record.query_id} adds up to the totals in {overall.query_id}.")


def _run_share(run: Run, gateway: QueryGateway, step: ShareStep) -> None:
    record = _execute(run, gateway, step.note, *share_query(step.share), step.share)
    if record.status != "ok":
        raise _Stop("failed", f"{record.query_id} failed: {record.error}.")


def _run_breakdown(run: Run, gateway: QueryGateway, context: Context, step: BreakdownStep) -> None:
    records = []
    for meaning, sql, params in breakdown_queries(step.breakdown):
        record = _execute(run, gateway, step.note, sql, params, meaning)
        if record.status != "ok":
            raise _Stop("failed", f"{record.query_id} failed: {record.error}.")
        records.append(record)
    overall, grouped = records
    if grouped.truncated:
        return  # it cannot be added up; its summary is withheld instead
    error = breakdown_error(overall, grouped, context.dimension_values[step.breakdown.dimension])
    if error:
        raise _Stop("failed", f"The breakdown cannot be used: {error}.")
    run.checks.append(
        f"{grouped.query_id} has every {step.breakdown.dimension} once and adds up exactly to "
        f"the total in {overall.query_id}."
    )


def _not_covered(run: Run, context: Context) -> tuple[str, ...]:
    """Say which periods the data covers only in part. They would look like a fall in sales."""
    first, end = context.first_date, context.last_date + timedelta(days=1)
    partial = {period for record in run.queries for period in _periods(record.meaning)
               if period.start < first or period.end > end}
    if not partial:
        return ()
    names = ", ".join(period.label for period in sorted(partial))
    return (f"The data covers {first} to {context.last_date}, so {names} is not complete."
            if len(partial) == 1 else
            f"The data covers {first} to {context.last_date}, so these periods are not complete: {names}.",)


def _periods(meaning: Meaning | None) -> tuple[Period, ...]:
    if meaning is None:
        return ()
    if isinstance(meaning, MetricMeaning):
        return meaning.periods
    if isinstance(meaning, ComparisonMeaning):
        return meaning.prior, meaning.current
    return (meaning.period,) if meaning.period else ()


def _conclude(run: Run) -> None:
    succeeded = [record for record in run.queries if record.status == "ok"]
    for record in succeeded:
        # A result cut short cannot be added up; its summary is withheld instead.
        if isinstance(record.meaning, ShareMeaning) and record.rows and not record.truncated:
            try:
                check_shares(record, record.meaning)
            except EvidenceError as error:
                raise _Stop("failed", f"{record.query_id} cannot be used: {error}.") from None
            run.checks.append(f"The groups in {record.query_id} add up exactly to its total.")
    summary = summarize(succeeded)
    run.claims, run.limitations = list(summary.claims), summary.limitations
    run.outcome = "answered"
    if any(record.truncated for record in succeeded):
        run.checks.append("Some results were cut to the row limit and may be incomplete.")
    if not any(record.rows for record in succeeded):
        run.message = "The queries ran but found no matching data."
    elif not run.claims:
        run.message = "No summary could be supported by evidence; see the query results."
