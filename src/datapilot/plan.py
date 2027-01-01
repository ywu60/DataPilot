"""Typed analysis plans, and strict parsing of plans proposed by a model."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol, Union

from datapilot.datasets import DIMENSIONS, METRICS, Context
from datapilot.measures import ADDITIVE, GROSS, splits

MODES = ("direct", "agent")
GROUPS = (*DIMENSIONS, "customer", "month", "quarter")
MAX_STEPS = {"direct": 1, "agent": 4}
MAX_ASSUMPTIONS = 10
MAX_ASSUMPTION_CHARS = 300
_MAX_REJECTED = 20


class PlanError(ValueError):
    """The proposed plan is malformed or uses something that is not offered.

    ``rejected`` keeps what the planner submitted, for the trace only.
    """

    def __init__(self, message: str, rejected: tuple[RejectedMaterial, ...] = ()) -> None:
        super().__init__(message)
        self.rejected = rejected


@dataclass(frozen=True, order=True)
class Period:
    start: date
    end: date  # exclusive

    @property
    def label(self) -> str:
        months = (self.end.year - self.start.year) * 12 + self.end.month - self.start.month
        if self.start.day == 1 and self.end.day == 1:
            if months == 12 and self.start.month == 1:
                return str(self.start.year)
            if months == 3 and self.start.month % 3 == 1:
                return f"{self.start.year}-Q{(self.start.month + 2) // 3}"
            if months == 1:
                return f"{self.start:%Y-%m}"
        return f"{self.start} to {self.end - timedelta(days=1)}"


@dataclass(frozen=True)
class MetricMeaning:
    """What a query written by our own code measures. Never set from model output."""

    metric: str  # a key of datasets.METRICS, and the result's last column
    groups: tuple[str, ...] = ()  # the result's other columns
    periods: tuple[Period, ...] = ()  # empty means all dates
    filters: tuple[tuple[str, str], ...] = ()  # (dimension, value)
    ranked: str = ""  # "highest" or "lowest" if only the first rows were requested
    limit: int = 0  # how many of them were requested; the data may have fewer

    def __post_init__(self) -> None:
        if (
            self.metric not in METRICS
            or any(group not in GROUPS for group in self.groups)
            or any(dimension not in DIMENSIONS for dimension, _ in self.filters)
            or self.ranked not in ("", "highest", "lowest")
        ):
            raise ValueError("unknown metric, group, filter or ranking")


@dataclass(frozen=True)
class ComparisonMeaning:
    """A comparison of two periods written by our own code. Never set from model output."""

    prior: Period
    current: Period
    dimension: str = ""  # empty for the overall totals
    metric: str = GROSS

    def __post_init__(self) -> None:
        if self.metric not in ADDITIVE or self.dimension and self.dimension not in splits(self.metric):
            raise ValueError("unknown measure or dimension")


@dataclass(frozen=True)
class _ByDimension:
    """Every group in one period, without filters or a row limit."""

    dimension: str
    period: Period | None = None  # None means all recorded dates

    def __post_init__(self) -> None:
        if self.dimension not in DIMENSIONS:
            raise PlanError(f"dimension must be one of {', '.join(DIMENSIONS)}")
        if self.period and self.period.start >= self.period.end:
            raise PlanError("the period must end after it starts")


def _check_split(metric: str, dimensions: tuple[str, ...]) -> None:
    if metric not in ADDITIVE:
        raise PlanError(f"only {', '.join(ADDITIVE)} can be compared or shown as shares")
    if not set(dimensions) <= set(splits(metric)):
        raise PlanError("orders can be split by region only, because one order can contain several products")


@dataclass(frozen=True)
class ShareMeaning(_ByDimension):
    """Each group's part of ALL gross sales, units or orders in one period.

    There is deliberately no filter or row limit, because either would leave it
    unclear what the percentages are a share of.
    """

    metric: str = GROSS

    def __post_init__(self) -> None:
        super().__post_init__()
        _check_split(self.metric, (self.dimension,))


class BreakdownMeaning(_ByDimension):
    """Each group's amount, checked against a separate total. Never set from model output."""


Meaning = Union[MetricMeaning, ComparisonMeaning, ShareMeaning, BreakdownMeaning]


@dataclass(frozen=True)
class SqlStep:
    """Run one SELECT through the gateway.

    ``note`` is the planner's own description and is never treated as fact. Without
    a ``meaning``, results are shown as raw values with no unit or interpretation.
    """

    note: str
    sql: str
    meaning: Meaning | None = None


@dataclass(frozen=True)
class CompareStep:
    """Compare gross sales, units or orders in two periods, overall and by dimension."""

    note: str
    prior: Period
    current: Period
    dimensions: tuple[str, ...]
    metric: str = GROSS

    def __post_init__(self) -> None:
        _check_split(self.metric, self.dimensions)


@dataclass(frozen=True)
class ShareStep:
    """Calculate shares of a total with our own query."""

    note: str
    share: ShareMeaning


@dataclass(frozen=True)
class BreakdownStep:
    """Calculate total gross sales, and the amount of every group, with our own queries."""

    note: str
    breakdown: BreakdownMeaning


Step = Union[SqlStep, CompareStep, ShareStep, BreakdownStep]


@dataclass(frozen=True)
class RejectedMaterial:
    """Planner text that was not used, kept only for diagnosis."""

    text: str
    reason: str


@dataclass(frozen=True)
class Ask:
    """The detail that one of our own clarifying questions is about."""

    slot: str  # "period" or "other"
    words: str = ""  # the unclear words of the user
    choices: tuple[str, ...] = ()  # replies to offer as buttons; they are read like any typed reply


@dataclass(frozen=True)
class Term:
    """Some words of the user, and what the model says that they mean. Not verified."""

    words: str
    means: str


@dataclass(frozen=True)
class Understanding:
    """What a model understood from the whole conversation. Untrusted, and never a fact.

    Every plan is compared with it, and both are compared with the user's own words.
    """

    reading: str
    measures: tuple[Term, ...] = ()
    periods: tuple[Term, ...] = ()
    groups: tuple[Term, ...] = ()
    filters: tuple[str, ...] = ()  # such as "region: West"
    cannot_cover: str = ""  # what the data does not record
    missing: str = ""  # for a clarifying question: the detail that it asks for
    settled: tuple[Term, ...] = ()  # what the latest reply settles: the user's words, and which detail


@dataclass(frozen=True)
class Plan:
    action: str  # "analyze", "clarify" or "refuse"
    message: str = ""  # the clarifying question or the reason for refusing
    steps: tuple[Step, ...] = ()
    assumptions: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()  # how our own code read the question; never set from model output
    ask: Ask | None = None  # for one of our own clarifying questions
    understood: Understanding | None = None
    decided_by: str = ""  # "model", or "check" if our own checks stopped the model's plan
    rejected: tuple[RejectedMaterial, ...] = ()  # model text that is not shown, for the trace only
    mismatch: bool = False  # the model's plan did not fit the user's words, so a second attempt may help


@dataclass(frozen=True)
class QueryRecord:
    """One executed or attempted query. ``query_id`` is what claims cite."""

    query_id: str
    sql: str
    params: dict[str, Any]
    status: str  # "ok", or the gateway error kind: "policy", "sql", "limit"
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    truncated: bool = False
    elapsed_ms: float = 0.0
    error: str = ""
    note: str = ""  # the planner's unverified description
    meaning: Meaning | None = None
    currency: str = "USD"  # of amounts in cents


class Planner(Protocol):
    """Turns a question into a plan. It never writes conclusions about results."""

    name: str

    def plan(self, question: str, context: Context, mode: str) -> Plan: ...

    def repair(self, question: str, context: Context, step: SqlStep, error: str) -> str | None:
        """Return corrected SQL, or None to give up."""

    def usage(self) -> dict[str, int]:
        """Model calls and tokens used since the last ``plan`` call."""


# The fields of a plan for each action, besides "action".
_PLAN_FIELDS = {
    "analyze": ("steps", "assumptions"),
    "clarify": ("message",),
    "refuse": ("message",),
}
# The fields of a step for each tool, besides "tool" and "purpose".
_STEP_FIELDS = {
    "sql": ("sql",),
    "compare_periods": ("prior_start", "prior_end", "current_start", "current_end", "dimensions", "metric"),
    "share_of_sales": ("dimension", "start", "end", "metric"),
    "sales_breakdown": ("dimension", "start", "end"),
}


def parse_plan(data: Any, mode: str) -> Plan:
    """Validate untrusted plan data in full. Anything unexpected is an error.

    An unknown field, such as a filter, may change what was asked for. Ignoring it
    would answer a different question with figures that look verified, so it makes
    the whole plan invalid, whatever its value.
    """
    if not isinstance(data, dict):
        raise PlanError("the plan must be a JSON object")
    try:
        return _parse_plan(data, mode)
    except PlanError as error:
        rejected = (error.rejected + _rejected(data))[:_MAX_REJECTED]
        raise PlanError(str(error), rejected) from None


def _parse_plan(data: dict[str, Any], mode: str) -> Plan:
    action = data.get("action")
    if action not in tuple(_PLAN_FIELDS):
        raise PlanError("action must be analyze, clarify or refuse")
    _refuse_unknown(
        _unknown_plan_fields(data),
        f"a plan with action {action}", " and ".join(_PLAN_FIELDS[action]),
    )
    if action != "analyze":
        return Plan(action, message=_text(data, "message"))
    steps = data.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS[mode]:
        raise PlanError(f"{mode} mode needs between 1 and {MAX_STEPS[mode]} steps")
    assumptions = data.get("assumptions", [])
    if not isinstance(assumptions, list) or not all(isinstance(a, str) for a in assumptions):
        raise PlanError("assumptions must be a list of text")
    if len(assumptions) > MAX_ASSUMPTIONS or any(
        len(text) > MAX_ASSUMPTION_CHARS for text in assumptions
    ):
        # Shortening them could hide a limit that the planner had stated.
        raise PlanError(
            f"there may be at most {MAX_ASSUMPTIONS} assumptions of at most "
            f"{MAX_ASSUMPTION_CHARS} characters each",
            tuple(
                RejectedMaterial(text[:500], "the assumptions were too many or too long")
                for text in assumptions[:_MAX_REJECTED]
            ),
        )
    return Plan(
        "analyze",
        steps=tuple(_parse_step(step, mode) for step in steps),
        assumptions=tuple(assumptions),
    )


def _unknown_plan_fields(data: dict[str, Any]) -> list[tuple[Any, Any]]:
    action = data.get("action")
    if action in tuple(_PLAN_FIELDS):
        known = _PLAN_FIELDS[action]
    else:  # keep to what no action accepts
        known = tuple(name for fields in _PLAN_FIELDS.values() for name in fields)
    return [(key, value) for key, value in data.items() if key != "action" and key not in known]


def _unknown_step_fields(step: dict[str, Any]) -> list[tuple[Any, Any]]:
    known = ("tool", "purpose", *_STEP_FIELDS.get(str(step.get("tool")), ()))
    return [(key, value) for key, value in step.items() if key not in known]


def _refuse_unknown(unknown: list[tuple[Any, Any]], owner: str, accepted: str) -> None:
    if unknown:
        # The names are untrusted, so only a short plain one is repeated.
        name = next((k for k, _ in unknown if re.fullmatch(r"[A-Za-z_]{1,30}", str(k))), None)
        raise PlanError(
            f"{owner} does not accept {f'the field {name}' if name else 'an unknown field'}, "
            f"only {accepted}"
        )


def _rejected(data: dict[str, Any]) -> tuple[RejectedMaterial, ...]:
    """Keep the unknown fields of an invalid plan, for diagnosis only."""
    extra = _unknown_plan_fields(data)
    steps = data.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict):
            extra += _unknown_step_fields(step)
    return tuple(
        RejectedMaterial(
            _shown(key, value), "planners may not supply conclusions or other extra content"
        )
        for key, value in extra[:_MAX_REJECTED]
    )


def _shown(key: Any, value: Any) -> str:
    try:
        return f"{key}: {value}"[:500]
    except RecursionError:
        return f"{key}: (nested too deeply to show)"[:500]


def _parse_step(step: Any, mode: str) -> Step:
    if not isinstance(step, dict):
        raise PlanError("each step must be a JSON object")
    tool = step.get("tool")
    if tool not in (("sql",) if mode == "direct" else tuple(_STEP_FIELDS)):
        raise PlanError(f"a step uses a tool that is not available in {mode} mode")
    accepted = f"{', '.join(_STEP_FIELDS[tool])} and purpose"
    _refuse_unknown(_unknown_step_fields(step), tool, accepted)
    if tool == "sql":
        return SqlStep(_text(step, "purpose"), _text(step, "sql", 10_000))
    if tool == "compare_periods":
        dimensions = step.get("dimensions", [])
        if not isinstance(dimensions, list) or not all(
            isinstance(d, str) and d in DIMENSIONS for d in dimensions
        ):
            raise PlanError(f"dimensions must come from {', '.join(DIMENSIONS)}")
        prior = Period(_date(step, "prior_start"), _date(step, "prior_end"))
        current = Period(_date(step, "current_start"), _date(step, "current_end"))
        if not prior.start < prior.end <= current.start < current.end:
            raise PlanError("periods must be in order and must not overlap")
        return CompareStep(
            _text(step, "purpose"), prior, current, tuple(dict.fromkeys(dimensions)), _additive(step)
        )
    period = None
    if step.get("start") is not None or step.get("end") is not None:
        period = Period(_date(step, "start"), _date(step, "end"))
    note, dimension = _text(step, "purpose"), _text(step, "dimension")
    if tool == "share_of_sales":
        return ShareStep(note, ShareMeaning(dimension, period, _additive(step)))
    return BreakdownStep(note, BreakdownMeaning(dimension, period))


def _additive(step: dict[str, Any]) -> str:
    """The measure of a comparison or share. Without one, it is gross sales."""
    metric = step.get("metric", GROSS)
    if metric not in ADDITIVE:
        raise PlanError(f"metric must be one of {', '.join(ADDITIVE)}")
    return metric


def _text(data: dict[str, Any], key: str, limit: int = 500) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise PlanError(f"{key} must be text of at most {limit} characters")
    return value.strip()


def _date(data: dict[str, Any], key: str) -> date:
    try:
        return date.fromisoformat(_text(data, key))
    except ValueError:
        raise PlanError(f"{key} must be a date such as 2025-10-01") from None
