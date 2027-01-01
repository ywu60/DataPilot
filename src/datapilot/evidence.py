"""Write the factual summary of a run from its query results.

All wording comes from fixed templates in this module, and every figure comes from
a cited result cell or from a check on cited cells. No text written by a planner or
model is accepted here. Names read from the database appear in quotation marks.

Queries written by our own code carry a ``meaning``, so their values have a known
metric, unit, period and filter. Results of other queries are reported by position
only: their column names are whatever the planner chose.

This guarantees where figures come from. It does not guarantee that the planner
chose the right query for the question.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

from datapilot.datasets import METRICS
from datapilot.measures import ADDITIVE, compared, shared
from datapilot.plan import (
    BreakdownMeaning,
    ComparisonMeaning,
    Meaning,
    MetricMeaning,
    Period,
    QueryRecord,
    ShareMeaning,
)

_LISTED_ROWS = 5
SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "CAD": "CA$", "AUD": "A$"}  # all have 100 cents
_UNITS = {
    **{column: metric.unit for column, metric in METRICS.items()},
    **{column: METRICS[metric].unit for metric in ADDITIVE for column in (*compared(metric)[:3], *shared(metric)[:2])},
    **dict.fromkeys(("change_bps", "share_of_net_change_bps", "share_bps"), "basis points"),
}


class EvidenceError(ValueError):
    """A result does not support the statement that was going to be made about it."""


@dataclass(frozen=True)
class Citation:
    query_id: str
    row: int  # counted from 0
    column: str
    value: Any
    unit: str  # empty for names and for columns without a known meaning


@dataclass(frozen=True)
class Claim:
    text: str
    evidence: tuple[Citation, ...]
    scope: tuple[str, ...]  # the dates and filters the figures cover


@dataclass(frozen=True)
class Summary:
    claims: tuple[Claim, ...]
    limitations: tuple[str, ...]


def summarize(records: Sequence[QueryRecord]) -> Summary:
    """Describe successful queries, and say where nothing could be concluded."""
    claims: list[Claim] = []
    limitations: list[str] = []
    for record in records:
        try:
            if record.status != "ok":
                raise EvidenceError("the query did not succeed")
            if record.meaning is None:
                found, notes = _raw_result(record)
            elif isinstance(record.meaning, BreakdownMeaning):
                found, notes = _breakdown(record, record.meaning)
            elif not record.rows:
                raise EvidenceError("it returned no rows")
            elif isinstance(record.meaning, MetricMeaning):
                found, notes = _metric(record, record.meaning)
            elif isinstance(record.meaning, ShareMeaning):
                found, notes = _shares(record, record.meaning)
            elif record.meaning.dimension:
                found, notes = _movers(record, record.meaning)
            else:
                found, notes = [_overall_change(record, record.meaning)], []
        except EvidenceError as error:
            limitations.append(f"{record.query_id}: no summary, because {error}.")
        else:
            claims += found
            limitations += [f"{record.query_id}: {note}" for note in notes]
    return Summary(tuple(claims), tuple(limitations))


def title(record: QueryRecord) -> str:
    """A heading written by this program, not by the planner."""
    return describe(record.meaning) if record.meaning else "Result of SQL written by the planner"


def describe(meaning: Meaning) -> str:
    if isinstance(meaning, ComparisonMeaning):
        part = f"by {meaning.dimension}" if meaning.dimension else "overall"
        return f"{METRICS[meaning.metric].label}, {meaning.prior.label} to {meaning.current.label}, {part}"
    if isinstance(meaning, ShareMeaning):
        return f"Share of {_name(meaning.metric)} by {meaning.dimension}{_when(_periods(meaning))}"
    if isinstance(meaning, BreakdownMeaning):
        return f"Gross sales by {meaning.dimension}{_when(_periods(meaning))}"
    groups = f" by {' and '.join(meaning.groups)}" if meaning.groups else ""
    return f"{METRICS[meaning.metric].label}{_filters(meaning)}{groups}{_when(meaning.periods)}"


def format_value(record: QueryRecord, column: str, value: Any) -> str:
    """Format with units only when our own code defined what the column means."""
    if value is None:
        return "not applicable"
    if isinstance(value, str):
        return value
    unit = unit_of(record, column)
    if unit == "USD cents":
        return _money(value, record.currency)
    if unit == "basis points":
        return f"{value / 100:,.{2 if column == 'share_bps' else 1}f}%"
    return f"{value:,}" if unit else str(value)


def unit_of(record: QueryRecord, column: str) -> str:
    """The unit, if our own code defined the column. "USD cents" stands for cents of any currency."""
    return _UNITS.get(column, "") if record.meaning else ""


def cite(record: QueryRecord, row: int, column: str) -> Citation:
    """Read one result cell, refusing anything that is not really there."""
    if record.status != "ok":
        raise EvidenceError("the query did not succeed")
    if column not in record.columns or not 0 <= row < len(record.rows):
        raise EvidenceError("it lacks a value that the summary needs")
    value = record.rows[row][record.columns.index(column)]
    if isinstance(value, float) and not math.isfinite(value):
        raise EvidenceError("it contains a value that is not a finite number")
    unit = unit_of(record, column).replace("USD", record.currency)
    return Citation(record.query_id, row, column, value, unit)


def _number(record: QueryRecord, row: int, column: str) -> Citation:
    citation = cite(record, row, column)
    if not _is_number(citation.value):
        raise EvidenceError("it contains a missing or non-numeric value")
    return citation


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _money(cents: float, currency: str) -> str:
    return f"{'-' if cents < 0 else ''}{SYMBOLS[currency]}{abs(cents) / 100:,.2f}"


def _shown(record: QueryRecord, cell: Citation, absolute: bool = False) -> str:
    return format_value(record, cell.column, abs(cell.value) if absolute else cell.value)


def _name(metric: str) -> str:
    """The measure inside a sentence."""
    return METRICS[metric].label.lower()


def _quoted(name: Any) -> str:
    return f"“{name}”"


def _covers(period: Period) -> str:
    return f"order dates from {period.start} up to but not including {period.end}"


# Queries written by a planner


def _raw_result(record: QueryRecord) -> tuple[list[Claim], list[str]]:
    if len(record.rows) != 1:
        more = "more than " if record.truncated else ""
        return [], [
            f"the planner's own SQL returned {more}{len(record.rows)} rows, "
            "shown without interpretation."
        ]
    cells = [
        (position, _number(record, 0, column))
        for position, column in enumerate(record.columns, 1)
        if _is_number(record.rows[0][position - 1])
    ]
    if not cells:
        return [], ["the planner's own SQL returned no numbers; see the raw result."]
    values = ", ".join(
        f"column {position} = {format_value(record, cell.column, cell.value)}"
        for position, cell in cells
    )
    text = f"The planner's own SQL returned one row: {values}. Units and meaning are not verified."
    return [Claim(text, tuple(cell for _, cell in cells), ())], []


# Single metrics written by our own code


def _filters(meaning: MetricMeaning) -> str:
    if not meaning.filters:
        return ""
    return " for " + ", ".join(
        f"{dimension} {_quoted(value)}" for dimension, value in meaning.filters
    )


def _when(periods: Sequence[Period]) -> str:
    if not periods:
        return " for all recorded dates"
    return " in " + " and ".join(period.label for period in periods)


def _metric(record: QueryRecord, meaning: MetricMeaning) -> tuple[list[Claim], list[str]]:
    labels = (("period",) if len(meaning.periods) == 2 else ()) + meaning.groups
    if record.columns != (*labels, meaning.metric):
        raise EvidenceError("its columns do not match its description")
    scope = tuple(_covers(period) for period in meaning.periods) + tuple(
        f"{dimension} = {value}" for dimension, value in meaning.filters
    )
    if not labels:
        if len(record.rows) != 1:
            raise EvidenceError("one value was expected")
        if record.rows[0][0] is None:
            raise EvidenceError("no orders match")
        cell = _number(record, 0, meaning.metric)
        text = f"{title(record)}: {format_value(record, cell.column, cell.value)}."
        return [Claim(text, (cell,), scope)], []

    cells = [_number(record, row, meaning.metric) for row in range(len(record.rows))]
    names = [tuple(cite(record, row, label) for label in labels) for row in range(len(cells))]

    def claim(intro: str, rows: Sequence[int]) -> Claim:
        parts = (
            f"{', '.join(_quoted(name.value) for name in names[row])} "
            f"({format_value(record, meaning.metric, cells[row].value)})"
            for row in rows
        )
        evidence = tuple(c for row in rows for c in (*names[row], cells[row]))
        return Claim(f"{title(record)}{intro}: {'; '.join(parts)}.", evidence, scope)

    values = [cell.value for cell in cells]
    if meaning.ranked:
        if values != sorted(values, reverse=meaning.ranked == "highest"):
            raise EvidenceError("its rows are not in the expected order")
        return [claim(f", {meaning.ranked} first", range(min(len(cells), _LISTED_ROWS)))], []
    if record.truncated:
        return [], ["the result was cut short, so no highest or lowest value is stated."]
    high, low = max(values), min(values)
    if len(cells) == 1:
        return [claim("", [0])], []
    if values.count(high) > 1 or values.count(low) > 1:
        return [], ["several groups tie, so no single highest or lowest is stated."]
    return [
        claim(", highest", [values.index(high)]),
        claim(", lowest", [values.index(low)]),
    ], []


# Comparisons written by our own code


def _compared_row(record: QueryRecord, row: int) -> tuple[Citation, Citation, Citation, Citation]:
    """Cite one comparison row after checking its change and percentage."""
    prior, current, change = (_number(record, row, column) for column in compared(record.meaning.metric)[:3])
    percent = cite(record, row, "change_bps")
    if change.value != current.value - prior.value:
        raise EvidenceError("its change does not equal the difference between the periods")
    if prior.value == 0:
        consistent = percent.value is None
    else:
        exact = 10_000 * change.value / prior.value
        consistent = _is_number(percent.value) and abs(percent.value - exact) <= 0.5 + 1e-6
    if not consistent:
        raise EvidenceError("its percentage does not match its amounts")
    return prior, current, change, percent


def _comparison_scope(meaning: ComparisonMeaning) -> tuple[str, ...]:
    return _covers(meaning.prior), _covers(meaning.current)


def _overall_change(record: QueryRecord, meaning: ComparisonMeaning) -> Claim:
    if len(record.rows) != 1 or record.columns != compared(meaning.metric):
        raise EvidenceError("its columns do not match its description")
    cells = prior, current, change, percent = _compared_row(record, 0)
    if change.value == 0:
        outcome = "no change"
    else:
        direction = "an increase" if change.value > 0 else "a decrease"
        outcome = f"{direction} of {_shown(record, change, True)}"
        if percent.value is None:
            outcome += " (no percentage, because the earlier value is zero)"
        else:
            outcome += f" ({abs(percent.value) / 100:,.1f}%)"
    text = (
        f"{METRICS[meaning.metric].label} were {_shown(record, prior)} in {meaning.prior.label} and "
        f"{_shown(record, current)} in {meaning.current.label}: {outcome}."
    )
    return Claim(text, cells, _comparison_scope(meaning))


def _movers(record: QueryRecord, meaning: ComparisonMeaning) -> tuple[list[Claim], list[str]]:
    dimension = meaning.dimension
    if record.columns[:5] != (dimension, *compared(meaning.metric)):
        raise EvidenceError("its columns do not match its description")
    rows = [_compared_row(record, row) for row in range(len(record.rows))]
    if record.truncated:
        return [], ["the result was cut short, so no largest change is stated."]
    changes = [change.value for _, _, change, _ in rows]
    claims: list[Claim] = []
    notes: list[str] = []
    for extreme, word in ((min(changes), "decrease"), (max(changes), "increase")):
        if extreme == 0 or (extreme < 0) != (word == "decrease"):
            continue  # nothing moved in this direction
        if changes.count(extreme) > 1:
            notes.append(f"several groups tie for the largest {word}, so none is named.")
            continue
        row = changes.index(extreme)
        name = cite(record, row, dimension)
        prior, current, change, _ = rows[row]
        text = (
            f"By {dimension}, the largest {word} was {_quoted(name.value)}: "
            f"{_shown(record, change, True)}, from {_shown(record, prior)} to {_shown(record, current)}."
        )
        claims.append(Claim(text, (name, prior, current, change), _comparison_scope(meaning)))
    if not claims and not notes:
        notes.append(f"{_name(meaning.metric)} did not change for any {dimension}.")
    return claims, notes


# Shares written by our own code


def _periods(meaning: ShareMeaning | BreakdownMeaning) -> tuple[Period, ...]:
    return (meaning.period,) if meaning.period else ()


def _full_scope(meaning: ShareMeaning | BreakdownMeaning) -> tuple[str, str]:
    return (
        _covers(meaning.period) if meaning.period else "all recorded order dates",
        f"every {meaning.dimension}, without filters",
    )


def check_shares(
    record: QueryRecord, meaning: ShareMeaning
) -> list[tuple[Citation, Citation, Citation, Citation]]:
    """Cite each group's name, sales, total and share, after checking the arithmetic."""
    if record.columns != (meaning.dimension, *shared(meaning.metric)):
        raise EvidenceError("its columns do not match its description")
    if not record.rows:
        raise EvidenceError("it returned no rows")
    rows = []
    for row in range(len(record.rows)):
        name, sales, total, share = (cite(record, row, column) for column in record.columns)
        if not all(type(cell.value) is int and cell.value >= 0 for cell in (sales, total)):
            raise EvidenceError("an amount is not a whole number of cents")
        if rows and total.value != rows[0][2].value:
            raise EvidenceError("its rows do not share one total")
        # Nearest basis point, with halves rounded up, in exact arithmetic.
        expected = (
            (20_000 * sales.value + total.value) // (2 * total.value) if total.value else None
        )
        if type(share.value) is not type(expected) or share.value != expected:
            raise EvidenceError("a percentage does not match its amounts")
        rows.append((name, sales, total, share))
    if sum(sales.value for _, sales, _, _ in rows) != rows[0][2].value:
        raise EvidenceError("the groups do not add up to the total")
    return rows


def _shares(record: QueryRecord, meaning: ShareMeaning) -> tuple[list[Claim], list[str]]:
    if record.truncated:
        return [], ["the result was cut short, so its groups cannot be checked against the total "
                    "and no shares are stated."]
    rows = check_shares(record, meaning)
    periods = _periods(meaning)
    scope = _full_scope(meaning)
    total = rows[0][2]
    if total.value == 0:
        text = (
            f"There were no {_name(meaning.metric)}{_when(periods)}, so shares by {meaning.dimension} "
            "do not apply."
        )
        return [Claim(text, (total,), scope)], []

    if [sales.value for _, sales, _, _ in rows] != sorted(
        (sales.value for _, sales, _, _ in rows), reverse=True
    ):
        raise EvidenceError("its rows are not in the expected order")
    listed = rows[:_LISTED_ROWS]
    shown = f", {len(listed)} of {len(rows)} listed" if len(listed) < len(rows) else ""
    parts = "; ".join(
        f"{_quoted(name.value)} {format_value(record, share.column, share.value)} "
        f"({_shown(record, sales)})"
        for name, sales, _, share in listed
    )
    text = f"{title(record)}, out of {_shown(record, total)}, largest first{shown}: {parts}."
    evidence = tuple(cell for row in listed for cell in row)
    rounded = sum(share.value for _, _, _, share in rows)
    notes = [] if rounded == 10_000 else [
        f"because of rounding, the shares add up to {rounded / 100:.2f}% instead of 100%. "
        "The amounts add up exactly."
    ]
    return [Claim(text, evidence, scope)], notes


# Breakdowns written by our own code. The run has already checked them against the total.


def _breakdown(
    record: QueryRecord, meaning: BreakdownMeaning
) -> tuple[list[Claim], list[str]]:
    if record.columns != (meaning.dimension, "gross_sales_cents"):
        raise EvidenceError("its columns do not match its description")
    if record.truncated:
        return [], ["the result was cut short, so its groups cannot be checked against the total "
                    "and are not summarized."]
    if not record.rows:
        return [], [f"the data contains no {meaning.dimension} to show."]
    rows = [tuple(cite(record, row, column) for column in record.columns)
            for row in range(len(record.rows))]
    amounts = [amount.value for _, amount in rows]
    if not all(type(amount) is int and amount >= 0 for amount in amounts):
        raise EvidenceError("an amount is not a whole number of cents")
    if amounts != sorted(amounts, reverse=True):
        raise EvidenceError("its rows are not in the expected order")
    scope = _full_scope(meaning)
    if amounts[0] == 0:
        text = f"{title(record)}: no sales for any {meaning.dimension}."
        return [Claim(text, tuple(amount for _, amount in rows), scope)], []

    listed = rows[:_LISTED_ROWS]
    shown = f", {len(listed)} of {len(rows)} listed" if len(listed) < len(rows) else ""
    parts = "; ".join(f"{_quoted(name.value)} {_shown(record, amount)}" for name, amount in listed)
    order = ", largest first" if len(rows) > 1 else ""
    claims = [Claim(f"{title(record)}{order}{shown}: {parts}.",
                    tuple(cell for row in listed for cell in row), scope)]
    notes = []
    if len(set(amounts)) != len(amounts):
        notes.append("some groups have equal sales; those are listed by name, not by rank.")
    if shown:
        if amounts.count(amounts[-1]) == 1:
            name, amount = rows[-1]
            text = f"{title(record)}, lowest: {_quoted(name.value)} {_shown(record, amount)}."
            claims.append(Claim(text, (name, amount), scope))
        else:
            notes.append("several groups tie for the lowest sales, so none is named.")
    return claims, notes
