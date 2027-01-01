"""Follow-up questions in rules mode, such as "only the West" or "by product" after an answer.

What was answered is known exactly, from the queries that ran. A follow-up replaces parts of it:
names of the same kind, the period, the groups, the measure or the ranking. All else stays. As in
``grammar.py``, the whole text must be understood, or nothing runs. The answer says how the
follow-up was read, because "and 2024?" does not repeat what it is about.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Sequence

from datapilot import offline
from datapilot.datasets import DIMENSIONS, Context
from datapilot.evidence import describe
from datapilot.grammar import _reduce, _tokens
from datapilot.measures import ADDITIVE, GROSS, splits
from datapilot.plan import (
    BreakdownMeaning,
    ComparisonMeaning,
    MetricMeaning,
    Period,
    Plan,
    QueryRecord,
    ShareMeaning,
)

if TYPE_CHECKING:
    from datapilot.offline import OfflinePlanner


@dataclass(frozen=True)
class Asked:
    """The question that an answer belongs to. Two periods mean a comparison."""

    metric: str
    groups: tuple[str, ...] = ()
    periods: tuple[Period, ...] = ()
    filters: tuple[tuple[str, str], ...] = ()
    ranking: tuple[int, str] | None = None  # how many, and DESC or ASC
    share: bool = False


def answered(queries: Sequence[QueryRecord]) -> Asked | None:
    """What the queries of one answer were about, or None if that is not certain."""
    meanings = [query.meaning for query in queries]
    if not meanings or None in meanings:
        return None
    last = meanings[-1]
    if isinstance(last, ComparisonMeaning):
        groups = tuple(m.dimension for m in meanings if m.dimension)
        return Asked(last.metric, groups, (last.prior, last.current))
    if isinstance(last, (ShareMeaning, BreakdownMeaning)):
        share = isinstance(last, ShareMeaning)
        return Asked(last.metric if share else GROSS, (last.dimension,), (last.period,) if last.period else (),
                     share=share)
    ranking = (last.limit, "DESC" if last.ranked == "highest" else "ASC") if last.ranked else None
    return Asked(last.metric, last.groups, last.periods, last.filters, ranking)


_GROUP = r"(?:regions?|product categor(?:y|ies)|categor(?:y|ies)|products?|customers?|months?|quarters?)"
_NAMES = r"(?:VR|VI|VC)(?: (?:and|or|,|, and|, or) (?:VR|VI|VC))*"
_BEFORE = (r"(?:the )?(?:(?:previous|preceding|earlier) (?:period|month|quarter|year)|"
           r"(?:period|month|quarter|year) (?:before|earlier))")
_AGAINST = r"(?:compared?(?: (?:it|that|this))? (?:with|to)|versus|vs)"
_COUNT = r"(?:[1-9][0-9]?|two|three|four|five|ten)"
_PART = "|".join((
    rf"(?:(?:in|for|of|from|on) )?(?:the )?{_NAMES}(?: customers)?",
    r"(?:(?:in|for|during) )?(?:the )?P(?: and (?:the )?P)?",
    rf"{_AGAINST} (?:(?:the )?P|{_BEFORE})",
    rf"(?:split |grouped |broken down )?(?:by|per) {_GROUP}(?: and {_GROUP})?|monthly|quarterly",
    r"(?:the )?(?:total )?(?:(?:gross )?sales|units(?: sold)?|(?:number of |how many )?(?:orders|customers)|"
    r"how many units|average order value|aov)",
    rf"(?:the )?(?:top|bottom)(?: {_COUNT})?(?: {_GROUP})?",
    r"as (?:a )?(?:shares?|percentages?|percent)",
    r"(?:(?:for|in) )?all (?:regions|products|categories|dates)",
))
_LEAD = r"(?:(?:and|but|now|ok|okay|then|what about|how about|only|just|show|show me|give me|the same|same|please|,) )*"
_TAIL = r"(?:(?: ,)? (?:only|instead|please|alone))*"
_FOLLOW_UP = re.compile(rf"{_LEAD}(?:{_PART})(?:(?: ,)?(?: and| but)? (?:only |just )?(?:{_PART}))*{_TAIL}")
_MEASURES = (  # the plain words that are enough in a follow-up
    (r"average order value|\baov\b", "average_order_value_cents"), (r"\bunits\b", "units"),
    (r"\borders\b", "orders"), (r"\b(?:number of|how many|by units|total) customers\b|^customers\b", "customers"),
    (r"\bsales\b", GROSS),
)
_HELP = (
    "You can change one or more parts of the earlier question, for example: “only the West”, “by product”, “in Q2 2025”, "
    "“units instead”, “top 3 products”, “as shares” or “compared with the previous quarter”. Or ask a complete new question."
)


def _ask(problem: str) -> offline._Unanswerable:
    return offline._Unanswerable("clarify", f"{problem} Nothing was calculated. {_HELP}")


def plan_follow_up(planner: OfflinePlanner, text: str, earlier: Asked, context: Context, mode: str) -> Plan:
    offline._check_scope(text)
    complete = planner.plan(text, context, mode)
    if complete.action == "analyze" and offline._PERIOD_TEXT.search(text) and any(
            re.search(metric.pattern, text) for metric in offline._METRICS):
        return _with_note(complete, "This names a measure and a period, so it was read as a new question.")
    reduced = " ".join(_tokens(_reduce(text, offline._PERIOD_TEXT, context.dimension_values)))
    if not _FOLLOW_UP.fullmatch(reduced):
        if complete.action == "analyze":
            return _with_note(complete, "This was read as a new question, without the earlier one.")
        raise _ask("DataPilot does not understand how this changes the earlier question.")
    assumptions: list[str] = []
    return _plan(_changed(text, reduced, earlier, context, assumptions), mode, assumptions)


def _changed(text: str, reduced: str, earlier: Asked, context: Context, assumptions: list[str]) -> Asked:
    """The earlier question with every part that the follow-up names."""
    asked = earlier
    names, rest = offline._filters(text, context)
    replaced = {dimension for dimension, _ in names} | {
        {"regions": "region", "products": "product", "categories": "category"}[word]
        for word in re.findall(r"\ball (regions|products|categories)\b", reduced)}
    asked = replace(asked, filters=(*(f for f in asked.filters if f[0] not in replaced), *names))

    measures = [column for pattern, column in _MEASURES if re.search(pattern, rest)]
    if len(measures) > 1:
        raise _ask("Please name one measure at a time.")
    if measures:
        asked = replace(asked, metric=measures[0])

    groups = list(dict.fromkeys(
        "category" if "categor" in word else word.rstrip("s")
        for phrase in re.findall(rf"\b(?:by|per) ({_GROUP}(?: and {_GROUP})?)", reduced)
        for word in phrase.split(" and ")))
    groups += [found.removesuffix("ly") for found in re.findall(r"\b(?:month|quarter)ly\b", reduced)]
    top = re.search(rf"\b(top|bottom)(?: ({_COUNT}))?(?: ({_GROUP}))?", reduced)
    if groups:
        asked = replace(asked, groups=tuple(groups), ranking=None)
    if top:
        if top[3]:
            asked = replace(asked, groups=("category" if "categor" in top[3] else top[3].rstrip("s"),))
        size = int(offline._NUMBER_WORDS.get(top[2], top[2] or 1))
        asked = replace(asked, ranking=(size, "DESC" if top[1] == "top" else "ASC"), share=False)

    asked = replace(asked, periods=_periods(text, reduced, asked, context, assumptions))
    if re.search(r"\bas (?:a )?(?:share|percent)", reduced):
        asked = replace(asked, share=True, ranking=None)
    return asked


def _periods(
    text: str, reduced: str, earlier: Asked, context: Context, assumptions: list[str]
) -> tuple[Period, ...]:
    if re.search(r"\ball dates\b", reduced):
        return ()
    if earlier.periods:  # "and Q4?" stays in the same year
        year = earlier.periods[-1].start.year
        text = offline._PERIOD_TEXT.sub(
            lambda m: m[0] if re.search(r"20\d\d", m[0]) or m["last"] else f"{m[0]} {year}", text)
    named = offline._periods(text, context, assumptions)
    if re.search(_BEFORE, reduced):
        if len(earlier.periods) != 1 or named:
            raise _ask("It is not clear which two periods should be compared.")
        prior, current = offline._comparison_periods(list(earlier.periods), context, assumptions)
        days = (current.end - current.start).days
        unit = re.search(r"\b(period|month|quarter|year)\b", reduced)[1]
        if unit != "period" and not {"month": 28, "quarter": 90, "year": 365}[unit] <= days <= {
                "month": 31, "quarter": 92, "year": 366}[unit]:
            raise _ask(f"{current.label} is not a {unit}. Please name the period to compare with.")
        return prior, current
    if not named:
        return earlier.periods
    if re.search(_AGAINST, reduced):
        named = sorted({*named, *(earlier.periods if len(named) == 1 else ())})
        if len(named) != 2:
            raise _ask("It is not clear which two periods should be compared.")
    elif len(named) == 1 and len(earlier.periods) == 2:
        raise _ask("The earlier question compares two periods. Please name both, as in “Q1 2025 and Q2 2025”.")
    if len(named) > 2 or len(named) == 2 and named[0].end > named[1].start:
        raise _ask("Please name one period, or two that do not overlap.")
    return tuple(named)


def _plan(asked: Asked, mode: str, assumptions: list[str]) -> Plan:
    metric = next(m for m in offline._METRICS if m.column == asked.metric)
    groups, periods, filters = list(asked.groups), list(asked.periods), list(asked.filters)
    assumptions.append(offline._DATES)
    if asked.metric == GROSS:
        assumptions.append(offline._GROSS_SALES)
    if asked.share:
        if asked.metric not in ADDITIVE:
            raise _ask("Shares are available for gross sales, units and orders.")
        if filters or len(periods) > 1 or len(groups) != 1 or groups[0] not in DIMENSIONS:
            raise _ask("Shares need one group (region, product or category) and one period, and no other condition.")
        if groups[0] not in splits(asked.metric):
            raise _ask(offline.ORDERS_BY_REGION)
        if not periods:
            assumptions.append(offline._ALL_DATES)
        plan = offline._share_steps(ShareMeaning(groups[0], periods[0] if periods else None, asked.metric),
                                    mode, assumptions)
    elif len(periods) == 2:
        if asked.ranking or any(group in offline._TIME_GROUPS for group in groups):
            raise _ask("A comparison of two periods cannot be ranked or split by month or quarter.")
        if asked.metric in ADDITIVE and not filters and set(groups) <= set(splits(asked.metric)):
            plan = offline._comparison_plan(asked.metric, *periods, groups, "", mode, assumptions)
        else:
            plan = offline._query_plan(metric, periods, groups, filters, None, assumptions)
    else:
        if asked.ranking and len(groups) != 1:
            raise _ask("A ranking needs one group, as in “top 3 products”.")
        plan = offline._amount_plan(metric, periods, groups, filters, asked.ranking, mode, assumptions)
    return _with_note(plan, f"Together with the earlier question, this was read as: {_described(asked)}.")


def _described(asked: Asked) -> str:
    if asked.share:
        return describe(ShareMeaning(asked.groups[0], *(asked.periods or (None,)), asked.metric))
    text = describe(MetricMeaning(asked.metric, asked.groups, asked.periods, asked.filters))
    if len(asked.periods) == 2:
        return f"{text}, compared"
    if asked.ranking:
        count, direction = asked.ranking
        return f"{text}, the {count} {'highest' if direction == 'DESC' else 'lowest'}"
    return text


def _with_note(plan: Plan, note: str) -> Plan:
    return replace(plan, notes=(*plan.notes, note))
