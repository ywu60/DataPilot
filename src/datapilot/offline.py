"""Rule-based planner: runs without a language model, network access or cost.

It recognises a limited set of sentences (see ``grammar.py``) and asks for
clarification when any part of a question falls outside it. It makes the workflow
usable and testable offline; results obtained with it say nothing about
language-model quality.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, Sequence

from datapilot.compare import comparison_queries
from datapilot.datasets import DIMENSIONS, UNKNOWN, Context
from datapilot.grammar import is_share_question, unsupported_part
from datapilot.measures import ADDITIVE, GROSS, splits
from datapilot.plan import (
    BreakdownMeaning,
    BreakdownStep,
    CompareStep,
    MetricMeaning,
    Period,
    Plan,
    ShareMeaning,
    ShareStep,
    SqlStep,
)
from datapilot.share import share_query

_FROM = """FROM orders AS o
JOIN order_items AS oi ON oi.order_id = o.order_id
JOIN customers AS c ON c.customer_id = o.customer_id
JOIN products AS p ON p.product_id = oi.product_id"""

_SALES = "SUM(oi.quantity * oi.unit_price_cents)"


@dataclass(frozen=True)
class _Metric:
    pattern: str
    column: str  # a key of datasets.METRICS
    sql: str


# The first match wins, so specific wordings come before general ones.
_METRICS = (
    _Metric(r"average order value|\baov\b", "average_order_value_cents",
            f"ROUND(1.0 * {_SALES} / COUNT(DISTINCT o.order_id))"),
    _Metric(r"\bunits?\b(?! price)|\bquantit|how many .*\bsold\b", "units",
            "SUM(oi.quantity)"),
    _Metric(r"how many customers|number of customers", "customers",
            f"COUNT(DISTINCT NULLIF(c.customer_name, '{UNKNOWN}'))"),
    _Metric(r"(?:how many|number of|count of) orders|order count", "orders",
            "COUNT(DISTINCT o.order_id)"),
    _Metric(r"\bsales\b|\bsold\b|\bsell(?:s|ing)?\b|\bspen[dt]\b",
            "gross_sales_cents", _SALES),
)

_GROUPS = {
    "region": (r"\bregions?\b", "region", DIMENSIONS["region"]),
    "category": (r"\bcategor(?:y|ies)\b", "category", DIMENSIONS["category"]),
    "product": (r"\bproducts?\b(?! categor)", "product", DIMENSIONS["product"]),
    "customer": (
        r"\b(?:by|per|each|which|top(?: \w+)?)(?: \w+)? customers?\b", "customer", "c.customer_name"
    ),
    "month": (r"\bmonthly\b|\b(?:by|per|each) month\b", "month", "substr(o.order_date, 1, 7)"),
    "quarter": (
        r"\bquarterly\b|\b(?:by|per|each) quarter\b",
        "quarter",
        "substr(o.order_date, 1, 4) || '-Q' || ((substr(o.order_date, 6, 2) + 2) / 3)",
    ),
}
_TIME_GROUPS = ("month", "quarter")

_WRITES = re.compile(
    r"\b(?:delete|truncate|insert|update|alter|erase|overwrite|remove)\b|\bdrop (?:the )?(?:table|database)\b"
)
_UNAVAILABLE = re.compile(
    r"\b(?:profits?|margins?|refunds?|returns|discounts?|tax(?:es)?|shipping|costs?|"
    r"inventory|stock|net revenue)\b"
)
_FUTURE = re.compile(r"\b(?:forecast|predict|projection|next (?:month|quarter|year))\b")
_UNSUPPORTED = re.compile(r"\b(?:median|correlat\w*)\b")
_CHANGE = re.compile(
    r"\b(?:chang\w*|compar\w*|versus|vs|why|fall|fell|drop\w*|declin\w*|decreas\w*|increas\w*|"
    r"grow\w*|grew|rise|rose|contribut\w*|difference|drove)\b"
)
# "Percent" alone can also describe a change, as in "by what percent did sales fall".
_SHARE = re.compile(r"\b(?:shares?|percentage|proportions?)\b")
_PERCENT = re.compile(r"\b(?:percent|per cent|percentages|fraction)\b|%")
_SHARE_AS_VERB = re.compile(
    r"\bshare (?:the|your|our|all|each|every|me|with|how|what|sales|gross|total)\b"
)
_CONTRIBUTE = re.compile(r"\bcontribut\w*\b")
# Used to point out a word that could be a filter or a different total. Whether the whole
# question is understood is decided by ``grammar.py``.
_SHARE_WORDS = frozenset(
    "a account accounted accounts all an and are as attributable bring brought by calculate came "
    "can come comes contribute contributed contributes contribution could did do does during each "
    "entire every find for from gave generate generated generates give gross had has have how i in "
    "is it its list me much of our overall please represent represented represents show split tell "
    "that the their to total was we were what whole would you".split()
)
_LOWEST = re.compile(r"\b(?:lowest|least|fewest|worst|bottom|smallest)\b")
_HIGHEST = re.compile(r"\b(?:top|highest|most|best|largest|biggest)\b")
_NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}

_MONTHS = ("january february march april may june july august september october november "
           "december").split()
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_PERIOD_TEXT = re.compile(
    r"\b(?:(?P<yq_year>20\d\d)[- ]?q(?P<yq>[1-4])"
    r"|(?:q(?P<q>[1-4])|(?P<ordinal>first|second|third|fourth) quarter)"
    r"(?:,? (?:of )?(?P<q_year>20\d\d))?"
    rf"|(?P<month>{'|'.join(m for m in _MONTHS if m != 'may')})(?:,? (?:of )?(?P<m_year>20\d\d))?"
    r"|(?P<may>may) (?P<may_year>20\d\d)"
    r"|(?P<year>20\d\d)"
    r"|(?P<last>last quarter))\b"
)


_DATES = "Dates follow each order's order date, and regions follow the customer."
_GROSS_SALES = (
    "Sales means gross sales: quantity times unit price, before any taxes, refunds or discounts."
)
ORDERS_BY_REGION = (
    "Orders can be compared or shown as shares by region only, because one order can contain several products. "
    "Would units sold help instead?"
)
MAX_LISTED_CHARS = 1_200  # for all names that a model is told; its prompt has a fixed size
_ALL_DATES = "No period was given, so all available dates are included."


class _Unanswerable(Exception):
    def __init__(self, action: str, message: str) -> None:
        super().__init__(message)
        self.action = action


class OfflinePlanner:
    name = "offline-rules-v4"  # 3 ignored words it did not know

    def plan(self, question: str, context: Context, mode: str) -> Plan:
        try:
            return self._plan(" ".join(question.lower().split()), context, mode)
        except _Unanswerable as reason:
            return Plan(reason.action, message=str(reason))

    def follow_up(self, text: str, earlier: Any, context: Context, mode: str) -> Plan:
        """Plan what a follow-up changes in the question before it, which was answered."""
        from datapilot.followup import plan_follow_up  # it builds on this module

        try:
            return plan_follow_up(self, " ".join(text.lower().split()), earlier, context, mode)
        except _Unanswerable as reason:
            return Plan(reason.action, message=str(reason))

    def repair(self, question: str, context: Context, step: SqlStep, error: str) -> None:
        return None

    def usage(self) -> dict[str, int]:
        return {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}

    def _plan(self, text: str, context: Context, mode: str) -> Plan:
        _check_scope(text)
        if _SHARE.search(text) or (
            _PERCENT.search(text) and not _CHANGE.search(_CONTRIBUTE.sub(" ", text))
        ):
            return _share_plan(text, context, mode)
        metric = next((m for m in _METRICS if re.search(m.pattern, text)), None)
        filters, text_without_filters = _filters(text, context)
        ranked_customers = re.search(r"which (?:\w+ )?customers|top (?:\w+ )?customers", text)
        if metric is None:
            raise _Unanswerable(
                "clarify",
                "Which measure do you mean: gross sales, orders, units sold or average order value?"
                + (" Net revenue is not recorded; only gross sales are." if "revenue" in text else ""),
            )
        assumptions: list[str] = []
        periods = _periods(text, context, assumptions)
        _check_complete(text, context)
        groups = [name for name, (pattern, _, _) in _GROUPS.items()
                  if re.search(pattern, text_without_filters)]
        if ranked_customers and "customer" not in groups:
            groups.append("customer")
        assumptions.append(_DATES)
        if metric.column == "gross_sales_cents":
            assumptions.append(_GROSS_SALES)

        comparing = len(periods) > 1 or (
            bool(_CHANGE.search(text)) and not any(g in groups for g in _TIME_GROUPS)
        )
        if comparing:
            prior, current = _comparison_periods(periods, context, assumptions)
            if metric.column in ADDITIVE and not filters and set(groups) <= set(splits(metric.column)):
                return _comparison_plan(metric.column, prior, current, groups, text, mode, assumptions)
            if metric.column == "orders" and re.search(r"\bwhich\b|contribut|\bdrove\b|\bbreak\b", text):
                raise _Unanswerable("clarify", ORDERS_BY_REGION)
            return _query_plan(metric, [prior, current], groups, filters, None, assumptions)
        ranking = _ranking(text, groups)
        if ranking is None and (_HIGHEST.search(text) or _LOWEST.search(text)):
            raise _unclear("")  # a ranking was asked for, but not of a group we can rank
        return _amount_plan(metric, periods, groups, filters, ranking, mode, assumptions)


def _amount_plan(
    metric: _Metric, periods: list[Period], groups: list[str], filters: list[tuple[str, str]],
    ranking: tuple[int, str] | None, mode: str, assumptions: list[str],
) -> Plan:
    if (
        mode == "agent"
        and metric.column == "gross_sales_cents"
        and len(groups) == 1
        and groups[0] in DIMENSIONS
        and not filters
        and not ranking
    ):
        if not periods:
            assumptions.append(_ALL_DATES)
        meaning = BreakdownMeaning(groups[0], periods[0] if periods else None)
        return Plan("analyze", steps=(BreakdownStep("", meaning),), assumptions=tuple(assumptions))
    return _query_plan(metric, periods, groups, filters, ranking, assumptions)


def _check_scope(text: str) -> None:
    if _WRITES.search(text):
        raise _Unanswerable("refuse", "DataPilot only reads data; it cannot change or delete it.")
    if match := _UNAVAILABLE.search(text):
        raise _Unanswerable(
            "refuse",
            f"The data does not record {match[0]}. It covers gross sales, orders, units, "
            "customers, products and regions.",
        )
    if _FUTURE.search(text):
        raise _Unanswerable("refuse", "DataPilot describes recorded sales and does not forecast.")
    if match := _UNSUPPORTED.search(text):
        raise _Unanswerable(
            "clarify",
            f"The offline planner cannot calculate a {match[0]}. Would totals by group help instead?",
        )


def _check_complete(text: str, context: Context) -> None:
    """Refuse to plan unless every part of the question is understood."""
    part = unsupported_part(text, _PERIOD_TEXT, context.dimension_values)
    if part is not None:
        raise _unclear(part)


def _unclear(part: str) -> _Unanswerable:
    problem = (
        f"The offline planner does not know how to apply {_quote(part)}"
        if part else "The offline planner does not understand the whole question"
    )
    return _Unanswerable(
        "clarify",
        f"{problem}, so nothing was calculated. It can filter only by region, product, category "
        "and whole months, quarters or years. For example: Show gross sales by region for Q3 2025.",
    )


def _quote(part: str) -> str:
    """Quote a word from the question, unless hidden characters could disturb our sentence."""
    return f"“{part[:40]}”" if part.isprintable() else "part of the question"


def _filters(text: str, context: Context) -> tuple[list[tuple[str, str]], str]:
    names = [(d, value) for d, values in context.dimension_values.items() for value in values]
    found = []
    for dimension, value in sorted(names, key=lambda name: -len(name[1])):  # longest first
        if value.lower() not in text:  # much faster than a pattern, with thousands of names
            continue
        pattern = rf"\b{re.escape(value.lower())}s?\b(?: {dimension}\b)?"
        if re.search(pattern, text):
            found.append((dimension, value))
            text = re.sub(pattern, " ", text)
    return sorted(found, key=names.index), text


def relevant(context: Context, texts: Sequence[str]) -> Context:
    """The context for a language model. Of a long list of names, it has only those in the texts."""
    long, room = {}, MAX_LISTED_CHARS
    for dimension, values in sorted(context.dimension_values.items(), key=lambda item: len(item[1])):
        room -= sum(len(value) + 14 for value in values)  # with the marks around a name
        if room < 0:
            long[dimension] = len(values)
    if not long:
        return context
    found, _ = _filters(" . ".join(" ".join(text.lower().split()) for text in texts), context)
    values = {d: tuple(v for other, v in found if other == d) if d in long else known
              for d, known in context.dimension_values.items()}
    return replace(context, dimension_values=values, left_out=long)


def _periods(text: str, context: Context, assumptions: list[str]) -> list[Period]:
    matches = list(_PERIOD_TEXT.finditer(text))

    def year_of(match: re.Match[str]) -> int | None:
        names = ("yq_year", "q_year", "m_year", "may_year", "year")
        return next((int(match[name]) for name in names if match[name]), None)

    periods: list[Period] = []
    for position, match in enumerate(matches):
        if match["last"]:
            periods.append(_latest_quarter(context))
            assumptions.append(f"The last quarter is {periods[-1].label}, the latest in the data.")
            continue
        year = year_of(match)
        if year is None:  # "Q3 and Q4 2025": borrow the next year mentioned, or the previous one
            nearby = [year_of(m) for m in matches[position:] + matches[:position][::-1]]
            year = next((y for y in nearby if y), None)
        if year is None:
            year = context.last_date.year
            assumptions.append(f"No year was given, so {year} is used.")
        month = match["month"] or match["may"]
        quarter = match["yq"] or match["q"] or _ORDINALS.get(match["ordinal"] or "")
        if quarter:
            periods.append(_quarter(year, int(quarter)))
        elif month:
            number = _MONTHS.index(month) + 1
            periods.append(Period(date(year, number, 1), _month_start(year, number + 1)))
        else:
            periods.append(Period(date(year, 1, 1), date(year + 1, 1, 1)))
    for period in periods:
        if period.end <= context.first_date or period.start > context.last_date:
            raise _Unanswerable(
                "refuse",
                f"There is no data for {period.label}. The data covers {context.first_date} "
                f"to {context.last_date}.",
            )
    return sorted(set(periods))


def _comparison_periods(
    periods: list[Period], context: Context, assumptions: list[str]
) -> tuple[Period, Period]:
    if len(periods) > 2:
        raise _Unanswerable("clarify", "Which two periods should be compared?")
    if len(periods) == 2:
        if periods[0].end > periods[1].start:
            raise _Unanswerable("clarify", "Those periods overlap. Which two should be compared?")
        return periods[0], periods[1]
    current = periods[0] if periods else _latest_quarter(context)
    months = (current.end.year - current.start.year) * 12 + current.end.month - current.start.month
    if months == 12:
        year = current.start.year - 1
        prior = Period(date(year, 1, 1), current.start)
    elif months == 3:
        before = current.start - timedelta(days=1)
        prior = _quarter(before.year, (before.month + 2) // 3)
    else:
        start = (current.start - timedelta(days=1)).replace(day=1)
        prior = Period(start, current.start)
    if prior.start < context.first_date:
        raise _Unanswerable("refuse", f"There is no complete earlier period before {current.label}.")
    assumptions.append(f"{current.label} is compared with the period before it, {prior.label}.")
    return prior, current


def _comparison_plan(
    metric: str, prior: Period, current: Period, groups: list[str], text: str, mode: str, assumptions: list[str]
) -> Plan:
    dimensions = [g for g in groups if g in DIMENSIONS]
    if not dimensions and re.search(r"\bwhy\b|contribut|\bdrove\b", text):
        dimensions = [name for name in ("region", "product") if name in splits(metric)]
    step = CompareStep("", prior, current, tuple(dimensions), metric)
    if mode == "agent":
        return Plan("analyze", steps=(step,), assumptions=tuple(assumptions))
    # The baseline gets one query: the first breakdown asked for, or else the overall change.
    meaning, sql, params = comparison_queries(step)[1 if dimensions else 0]
    step = SqlStep("", _with_values(sql, params), meaning)
    return Plan("analyze", steps=(step,), assumptions=tuple(assumptions))


def _with_values(sql: str, params: dict[str, str]) -> str:
    """Write dates into our own SQL, as the baseline's single query has no parameters."""
    for name, value in params.items():
        sql = re.sub(rf":{name}\b", f"'{value}'", sql)
    return sql


def _share_plan(text: str, context: Context, mode: str) -> Plan:
    """Plan a share of all gross sales, units or orders, or ask about anything that might change the total."""

    def ask(problem: str) -> _Unanswerable:
        return _Unanswerable(
            "clarify",
            f"{problem} DataPilot can show each region's, product's or category's share of all "
            "gross sales or units, or each region's share of all orders, in one period, for example: What share of gross sales came from each "
            "region in Q3 2025?",
        )

    if _CHANGE.search(_CONTRIBUTE.sub(" ", text)):
        raise ask("Do you want shares in one period, or the change between two periods?")
    if _HIGHEST.search(text) or _LOWEST.search(text):
        raise ask("Shares cannot be limited to the highest or lowest groups.")
    if _SHARE_AS_VERB.search(text):
        raise ask("Do you want percentages, or only the amounts?")
    filters, _ = _filters(text, context)
    if filters:
        names = ", ".join(value for _, value in filters)
        raise ask(f"Shares cannot be limited to {names}.")
    rest = _PERCENT.sub(" ", _SHARE.sub(" ", text))
    named = [metric for metric, pattern in _SHARED_MEASURES.items() if re.search(pattern, rest)]
    if len(named) != 1 or any(
        re.search(metric.pattern, rest) for metric in _METRICS if metric.column not in ADDITIVE
    ):
        raise ask("Which measure do you mean?")
    groups = [name for name, (pattern, _, _) in _GROUPS.items() if re.search(pattern, rest)]
    if len(groups) != 1 or groups[0] not in DIMENSIONS:
        raise ask("Which one group do you want shares for: region, product or category?")
    if groups[0] not in splits(named[0]):
        raise ask(ORDERS_BY_REGION)
    assumptions: list[str] = []
    periods = _periods(text, context, assumptions)
    if len(periods) > 1 or _names_an_end(rest):
        raise ask("Which single period do you mean?")

    words = _other_words(re.sub(r"\bmakes? up\b", " ", rest), groups[0])
    unknown = [word for word in words if word not in _SHARE_WORDS]
    if unknown:
        raise ask(f"It is unclear how {_quote(unknown[0])} should affect the total.")
    if not is_share_question(text, _PERIOD_TEXT, context.dimension_values):
        raise ask("It is unclear what the shares should be out of.")

    if not periods:
        assumptions.append(_ALL_DATES)
    assumptions += [_DATES] + [_GROSS_SALES] * (named[0] == GROSS)
    return _share_steps(ShareMeaning(groups[0], periods[0] if periods else None, named[0]), mode, assumptions)


_SHARED_MEASURES = {GROSS: r"\bsales\b", "units": r"\bunits?\b", "orders": r"\borders?\b"}


def _share_steps(meaning: ShareMeaning, mode: str, assumptions: list[str]) -> Plan:
    if mode == "agent":
        return Plan("analyze", steps=(ShareStep("", meaning),), assumptions=tuple(assumptions))
    step = SqlStep("", _with_values(*share_query(meaning)), meaning)
    return Plan("analyze", steps=(step,), assumptions=tuple(assumptions))


def _names_an_end(text: str) -> bool:
    """Whether a date is only the end of a period, as in "up to 2025"."""
    return bool(re.search(rf"\b(?:to|by|as of) {_PERIOD_TEXT.pattern}", text))


def _other_words(text: str, group: str) -> list[str]:
    """The words left after the measure, the group and the period."""
    text = _PERIOD_TEXT.sub(" ", text)
    text = re.sub(r"\bproduct categor(?:y|ies)\b|\bsales\b|\bunits(?: sold)?\b|\borders\b", " ", text)
    text = re.sub(r"\ball (?:recorded |available )?(?:time|dates)\b", " ", text)
    text = re.sub(_GROUPS[group][0], " ", text)
    return re.findall(r"[^\s.,;:!?'’\"()]+", re.sub(r"['’]s?(?!\w)", " ", text))


def _query_plan(
    metric: _Metric,
    periods: list[Period],
    groups: list[str],
    filters: list[tuple[str, str]],
    ranking: tuple[int, str] | None,
    assumptions: list[str],
) -> Plan:
    columns = [f"{_GROUPS[g][2]} AS {_GROUPS[g][1]}" for g in groups]
    names = [_GROUPS[g][1] for g in groups]
    conditions = []
    if periods:
        conditions.append(
            "(" + " OR ".join(
                f"(o.order_date >= '{p.start}' AND o.order_date < '{p.end}')" for p in periods
            ) + ")"
        )
    else:
        assumptions.append(_ALL_DATES)
    if len(periods) == 2:
        columns.insert(
            0,
            f"CASE WHEN o.order_date < '{periods[0].end}' THEN '{periods[0].label}' "
            f"ELSE '{periods[1].label}' END AS period",
        )
        names.insert(0, "period")
    for dimension in dict.fromkeys(d for d, _ in filters):
        values = ", ".join(
            "'" + value.replace("'", "''") + "'" for d, value in filters if d == dimension
        )
        conditions.append(f"{DIMENSIONS[dimension]} IN ({values})")

    sql = f"SELECT {', '.join([*columns, f'{metric.sql} AS {metric.column}'])}\n{_FROM}"
    if conditions:
        sql += "\nWHERE " + "\n  AND ".join(conditions)
    if names:
        sql += f"\nGROUP BY {', '.join(names)}"
        if ranking:
            limit, direction = ranking
            sql += f"\nORDER BY {metric.column} {direction}, {names[0]}\nLIMIT {limit}"
        else:
            sql += f"\nORDER BY {', '.join(names)}"

    meaning = MetricMeaning(
        metric.column,
        tuple(groups),
        tuple(periods),
        tuple(filters),
        "" if not ranking else "highest" if ranking[1] == "DESC" else "lowest",
        ranking[0] if ranking else 0,
    )
    return Plan("analyze", steps=(SqlStep("", sql, meaning),), assumptions=tuple(assumptions))


def _ranking(text: str, groups: list[str]) -> tuple[int, str] | None:
    direction = "ASC" if _LOWEST.search(text) else "DESC" if _HIGHEST.search(text) else None
    if direction is None or not groups:
        return None
    count = re.search(r"\b(?:top|bottom|best|worst|which) (\d{1,2}|two|three|four|five|ten)\b", text)
    if not count:
        return 1, direction
    return max(1, int(_NUMBER_WORDS.get(count[1], count[1]))), direction


def _month_start(year: int, month: int) -> date:
    return date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def _quarter(year: int, quarter: int) -> Period:
    first = quarter * 3 - 2
    return Period(date(year, first, 1), _month_start(year, first + 3))


def two_quarters(last_date: date) -> tuple[str, str]:
    """The latest quarter that ends in the data and the one before, as in "Q3 2025"."""
    current = _latest_full_quarter(last_date)
    before = _latest_full_quarter(current.start - timedelta(days=1))
    return tuple(f"Q{(p.start.month + 2) // 3} {p.start.year}" for p in (before, current))


def _latest_quarter(context: Context) -> Period:
    return _latest_full_quarter(context.last_date)


def _latest_full_quarter(last_date: date) -> Period:
    """The latest quarter that the data covers to its final day."""
    day = last_date + timedelta(days=1)
    quarter = _quarter(day.year, (day.month + 2) // 3)
    before = quarter.start - timedelta(days=1)
    return _quarter(before.year, (before.month + 2) // 3)
