"""Compares the plan of a local model with the user's own words.

A small model can leave out a condition and still write a valid plan. The answer would look
verified, but it would be for another question. These checks run after the model has decided, and
before any query. They compare the plan with what the model says that it understood, and with what
the user's messages fix (see ``said.py``). DataPilot asks instead of answering if something differs.

They know a limited list of conditions, so they cannot prove that a plan is right. Words that no
list knows are reported next to the answer, so that nothing is left out silently.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta
from difflib import get_close_matches
from typing import Iterable, Sequence

from datapilot.datasets import Context
from datapilot.measures import cannot_split
from datapilot.offline import _filters
from datapilot.periods import Mentions, PeriodQuestion, find, fits, period_spans, resolve
from datapilot.plan import (
    MAX_STEPS,
    BreakdownStep,
    CompareStep,
    MetricMeaning,
    Period,
    ShareStep,
    SqlStep,
    Step,
    Understanding,
)
from datapilot.requested import NAMES, Figure, Request
from datapilot.said import Mismatch, Said, Unsettled, group_names, quoted

_AMOUNT = re.compile(
    r"\b(?:over|under|above|below|more than|less than|fewer than|greater than|at least|at most|"
    r"exceed\w*|up to|between) \$?(?!20\d\d\b)\d|[<>]=? ?\$?\d"
)
_ADDED = re.compile(r"\b(?:together|combined|altogether|sum)\b")
_TOGETHER = re.compile(r"\b(?:together|combined|altogether|in total|total|sum|throughout|across)\b")
# Everyday words that do not limit what is asked.
_ORDINARY = frozenset(
    "a about against account accounted accounting add added after all also although am amount amounts an and "
    "any anything are around as ask at average away back bad badly be been before behind being best better between "
    "big bigger biggest both bottom break breakdown bring bringing brought business but buy buying "
    "bought by calculate came can category categories change changed changes chart come comes coming "
    "company compare compared comparing comparison complete contribute contributed contributing "
    "contribution could count customer customers data dataset date dates day days decline declined "
    "decrease decreased did difference differ display do does doing dollar dollars done down drive "
    "driver drivers driving drop dropped drove during each earn earned earning either every everyone everything exactly "
    "explain fall fared fares fell few fewer fewest figure figures find first five for four from full "
    "gain gained gave generate generated get give given go goes going good got graph great grew gross "
    "group grouped grow growth had half happen happened has have having hello help here hey hi high "
    "higher highest hold how i in include included including income increase increased individual "
    "individually into is it item items its just kindly know largest lead leading least less let like "
    "list look looking looks lose lost low lower lowest made main make makes making many may me mean "
    "money month monthly months more most move moved much my name need number numbers of off ok okay on "
    "one ones only or order ordered orders our out over overall overview part people per percent "
    "percentage perform performance performed performers performing period periods piece pieces place "
    "placed please point portion product products proportion provide pull purchase purchased "
    "purchases put quantity quantities quarter quarterly quarters question quick quickly rank ranked "
    "ranking rather ratio really record recorded records region regional regions report represent "
    "represented respective respectively responsible result results revenue right rise rose sale sales "
    "same saw say second see sell selling sells separate separately share shares she should show "
    "showing shown single slice slices slow smallest so sold some spend spent split splits start "
    "statistics stats strong strongest sum summarize summary table take taken tell ten terms than thank "
    "thanks that the their them then there these they thing things think third this three through "
    "throughout to together told top total totals trend trends turn two type types unit units up us "
    "value values versus very vs want wanted was way we weak weakest went were what when where whether "
    "which while who whole why will well with within wonder wondering working worst worth would year years "
    "yearly you your exact item's whose it's i'd i'm i've what's we've let's order's how's that's "
        "actually agree answered chosen clear consider correct correction dataset's detail don't fine forget "
        "instead keep kept latest leave mean means meant mention mentioned newest no nothing old older oldest "
        "please plus prefer previous shop store something recent recently refer said selected selection sorry still sure switch "
        "talking too use used using wants without words yeah yep yes".split()
)


def check(said: Said, understood: Understanding, steps: Sequence[Step], context: Context, mode: str) -> None:
    """Raise ``Unsettled`` if the plan must not run."""
    if reason := too_many(said, mode) or unclear(said.request):
        raise Unsettled("clarify", reason, _pairings(said))
    if reason := (
        problem(said, context, steps) or _unknown_measure(said, understood, steps, context)
        or _contradiction(said, understood, steps, context)
    ):
        raise Mismatch("clarify", f"{reason} Nothing was calculated.")


def _pairings(said: Said) -> tuple[str, ...]:
    """Short replies that settle "sales by region and orders"."""
    groups = sorted({g for f in said.request.figures for g in f.groups}) or group_names(said.text)
    if said.request.unclear != "groups" or len(said.measures) != 2 or len(groups) != 1:
        return ()
    first, second = (NAMES[column] for column in said.measures)
    by = f"by {groups[0]}"
    return (f"Both {by}", f"{first.capitalize()} {by}, {second} overall", f"{second.capitalize()} {by}, {first} overall")


def too_many(said: Said, mode: str) -> str | None:
    """Say so if the user wants more measures than one plan can show."""
    limit = MAX_STEPS[mode]
    if len(said.measures) <= limit:
        return None
    names = _list(NAMES[column] for column in said.measures)
    if mode == "direct":
        return (
            f"You asked for {len(said.measures)} figures ({names}), but this mode runs only one query. "
            "Use the agent mode, or ask for one figure. Nothing was calculated."
        )
    return (
        f"You asked for {len(said.measures)} figures ({names}), but one answer can show at most {limit}. "
        "Which ones do you want first? Nothing was calculated."
    )


def unclear(request: Request) -> str | None:
    """Ask, if the figures can be read in several ways or are of a kind that we do not have."""
    if request.unclear == "groups":
        return (
            "It is not clear which figures you want for each group and which only in total. Please "
            "name the group after each measure, as in “gross sales by region and number of orders by "
            "region”, or ask two questions. Nothing was calculated."
        )
    if request.unclear == "kinds":
        return (
            "The question asks for a share or a change together with other figures. Please ask for "
            "one of them at a time. Nothing was calculated."
        )
    if request.unclear == "ranking":
        return (
            "It is not clear which ranking you want. Please ask for one ranking at a time, as in "
            "“top 3 products by units sold in 2025”. Nothing was calculated."
        )
    for figure in request.figures:
        if figure.kind in ("share", "change") and (reason := cannot_split(figure.column, figure.groups)):
            return f"{reason} Nothing was calculated."
    return None


def problem(said: Said, context: Context, steps: Sequence[Step]) -> str | None:
    """Say what the plan got wrong or left out, or return None."""
    text, mentions, request, names = said.text, said.mentions, said.request, said.names
    raw = [step for step in steps if isinstance(step, SqlStep) and step.meaning is None]
    checked = [step for step in steps if step not in raw]
    kinds = {figure.kind for figure in (*request.figures, *said.added)}

    for step in checked:
        comparing = isinstance(step, CompareStep)
        if not fits(_periods(step), mentions, comparing) or (
            comparing and len(mentions.periods) == 1 and "change" not in kinds
        ):
            if not mentions.periods:
                return "No period was named, but the plan uses one. Which dates do you mean?"
            if mentions.prior:
                wanted = _list(p.label for p in sorted((*mentions.periods, mentions.prior)))
                return (
                    f"The question needs {wanted}, but the plan uses "
                    f"{_list(p.label for p in sorted(_periods(step))) or 'all dates'}, so it was not run. "
                    "You can ask again and name both periods."
                )
            return (
                f"The question names {_list(p.label for p in mentions.periods)}, but the plan uses "
                f"{_list(p.label for p in sorted(_periods(step))) or 'all dates'}. "
                "Please name the dates in another way."
            )
        if _merges(step, mentions) and not _TOGETHER.search(text) and not mentions.range_word:
            return (
                f"The question names {_list(p.label for p in mentions.periods)}, but the plan adds "
                "them together. Do you want one total, or a comparison?"
            )
    for step in raw:
        if not _sql_dates_fit(step.sql, mentions.periods):
            return "The plan's SQL does not use the dates in the question. Please ask in a simpler way."

    for dimension, value in names:
        for step in steps:
            if step in raw:
                covered = f"'{value.lower()}'" in step.sql.lower()
            else:
                covered = (dimension, value) in _filters_of(step) or (
                    dimension in _groups(step) and not _ranked(step) and not _filters_of(step))
            if (dimension, value) in said.limits and (dimension, value) not in _filters_of(step) and step not in raw:
                # A list of every region has the West in it, but after "only the West" its total would be wrong.
                if isinstance(step, (CompareStep, ShareStep)):
                    return f"Shares and comparisons always cover everything, so they cannot be limited to “{value}”."
                covered = False
            if not covered:
                return f"The plan leaves out “{value}”. Please ask in another way."
    for step in checked:
        for dimension, value in said.dropped:
            if dimension in _groups(step) and not any(d == dimension for d, _ in _filters_of(step)):
                return f"The plan also shows “{value}”, which you replaced or took back."
        for dimension, value in _filters_of(step):
            if (dimension, value) in said.dropped:
                return f"The plan is limited to “{value}”, which you replaced or took back."
            if (dimension, value) not in names and value.lower()[:4] not in text:
                if typed := _typing_mistake(value, unused_words(text, context, mentions)):
                    raise Unsettled("clarify", f"“{typed}” is not a name in the data. Do you mean {value}?", ("Yes", "No"))
                return f"The plan is limited to “{value}”, which the question does not mention."

    # Only our own tools count here. What the model's own SQL or its description covers is unknown.
    used = {_measure(step) for step in checked}
    if missing := [NAMES[column] for column in said.measures if column not in used]:
        return (
            f"The plan has no checked figure for {_list(missing)}. Please ask in another way, or "
            "for one figure at a time."
        )
    if checked:
        if not kinds & {"share", "change"} and re.search(r"\bhow many\b", text) and used <= {"gross_sales_cents"}:
            return "The question asks for a number, but the plan gives amounts of money."
        if said.excludes:
            return "DataPilot's own tools cannot leave out part of the sales. Name what to include instead."
        if _AMOUNT.search(mentions.rest):
            return "DataPilot's own tools cannot filter by an amount or a number."
    dimensions = [dimension for dimension, _ in names]
    if kinds == {"amount"} and _ADDED.search(text) and any(isinstance(s, CompareStep) for s in checked):
        return "The question asks for the periods together, but the plan compares them."
    figures = request.figures or (Figure(""),) * (request.contrasts and len(dimensions) > len(set(dimensions)))
    for figure in figures:
        if request.contrasts and figure.kind == "amount":
            # "Compare West and East": one figure for both together is not a comparison.
            figure = replace(figure, groups=figure.groups | {d for d in dimensions if dimensions.count(d) > 1})
        if not _shown(figure, checked, frozenset(dimensions) | said.added_groups):
            return f"The plan does not show {_describe(figure)}. Please ask in another way."
    for figure in said.added:
        if not _included(figure, checked):
            return f"The plan does not show {_describe(figure, False)}. Please ask in another way."
    if not kinds & {"highest", "lowest"} and any(map(_ranked, checked)):
        return "The plan shows only the first entries of a list, which the question does not ask for."
    return None


def _included(figure: Figure, steps: Iterable[Step]) -> bool:
    """Whether a figure that a later message names is there, in any grouping."""
    own = [step for step in steps if figure.column in ("", _measure(step)) and figure.groups <= set(_groups(step))]
    if figure.kind in ("highest", "lowest"):
        return any(_ranked(step) == figure.kind and figure.count in (0, step.meaning.limit) for step in own)
    kind = {"share": ShareStep, "change": CompareStep}.get(figure.kind)
    return any(kind is None or isinstance(step, kind) for step in own)


def _unknown_measure(
    said: Said, understood: Understanding, steps: Sequence[Step], context: Context
) -> str | None:
    """Ask before a word that we do not know, such as "footfall", is shown as a recorded measure."""
    for term in understood.measures:
        if term.means in said.measures or not any(
                _measure(step) == term.means for step in steps if not isinstance(step, SqlStep) or step.meaning):
            continue
        # If the model does not quote the user, any unknown word may be the measure.
        unknown = unused_words(term.words.lower() if quoted(term.words, said.messages) else said.mentions.rest or said.text, context)
        if not unknown:
            continue
        if not any(get_close_matches(word, _MEASURE_WORDS, 1, 0.75) for word in unknown):  # a typing mistake
            word = f"“{unknown[0][:30]}”" if unknown[0].isprintable() else "That figure"
            return f"{word} is not a name that the data uses. Do you mean {NAMES[term.means]}?"
    return None


_MEASURE_WORDS = ("sales", "orders", "order", "units", "unit", "customers", "customer", "average", "value", "gross")


def _contradiction(
    said: Said, understood: Understanding, steps: Sequence[Step], context: Context
) -> str | None:
    """Compare what the model says that it understood with its own plan and with the user's dates and names."""
    checked = [step for step in steps if not (isinstance(step, SqlStep) and step.meaning is None)]
    if not checked:
        return None
    differs = "The model's plan differs from what it understood ({}), so it was not run. Please say it in another way."
    if missing := [NAMES[t.means] for t in understood.measures if t.means not in set(map(_measure, checked))]:
        return differs.format(_list(missing))
    shown = {group for step in checked for group in _groups(step)} | {d for step in checked for d, _ in _filters_of(step)}
    # "in 2025" read as "by month" is a slip of the model, and the plan is right not to follow it.
    if missing := [t.means for t in understood.groups if t.means not in shown
                   and not (period_spans(t.words) and not group_names(t.words))]:
        return differs.format(f"by {_list(missing)}")
    filters = {f"{d}: {value}" for step in checked for d, value in _filters_of(step)}
    if missing := [f for f in understood.filters if f not in filters and f.split(": ")[0] not in shown]:
        return differs.format(_list(missing))
    if extra := [f for f in sorted(filters) if f not in understood.filters]:
        return differs.format(f"the plan is also limited to {_list(extra)}")
    used = set().union(*map(_periods, checked))
    meant = {resolve(term.means, context) for term in understood.periods} - {None}
    if meant and not meant <= used and not _covers(used, meant):
        return differs.format(_list(period.label for period in sorted(meant)))
    allowed = {*said.mentions.periods, *used}
    # The reading may repeat what the data covers: its first and last day, or every region.
    reading = understood.reading
    for day in (context.first_date, context.last_date, context.last_date + timedelta(days=1)):
        reading = reading.replace(str(day), " ")
    for start, end in period_spans(reading):
        words = reading[start:end]
        try:
            named = set(find(words, context).periods)
        except PeriodQuestion:
            continue
        if re.search(r"20\d\d", words) and not all(any(a.start <= p.start and p.end <= a.end for a in allowed) for p in named):
            return differs.format(words)
    names, _ = _filters(reading.lower(), context)
    if other := [value for d, value in names if (d, value) not in said.names and value.lower()[:4] not in said.text
                 and not all((d, every) in names for every in context.dimension_values[d])]:
        return differs.format(other[0])
    return None


def _covers(used: set[Period], meant: set[Period]) -> bool:
    """Whether one planned period is exactly all the understood ones, such as two quarters in a row."""
    return any(p.start == min(meant).start and p.end == max(m.end for m in meant) for p in used)


def _describe(figure: Figure, overall: bool = True) -> str:
    name = NAMES.get(figure.column, "the figures")
    groups = f" by {_list(sorted(figure.groups))}" if figure.groups else ""
    if figure.kind == "share":
        return f"percentage shares of {name}{groups}"
    if figure.kind == "change":
        return f"a comparison of {name} in two periods{groups}"
    if figure.kind != "amount":
        return f"the {figure.kind} {f'{figure.count} ' if figure.count else ''}entries for {name}{groups}"
    return f"{name}{groups}" if groups or not overall else f"{name} as one overall figure"


def _shown(figure: Figure, steps: Iterable[Step], named: frozenset[str]) -> bool:
    """Whether our own tools show exactly this figure.

    Groups in other steps do not count, and neither does a list that was cut to its top entries
    without being asked for. ``named`` has the dimensions of the names in the question.
    """
    own = [step for step in steps if figure.column in ("", _measure(step))]
    if figure.kind in ("highest", "lowest"):
        return any(
            _ranked(step) == figure.kind and figure.count in (0, step.meaning.limit)
            and (not figure.groups or set(_groups(step)) == figure.groups)
            for step in own
        )
    if figure.kind == "change":
        own = [step for step in own if isinstance(step, CompareStep)]
    elif figure.kind == "share":
        own = [step for step in own if isinstance(step, ShareStep)]
    else:
        own = [step for step in own if not _ranked(step)]
    if not figure.groups:
        # Breakdowns, shares and comparisons always come with the overall figure. "Orders in the
        # West" may also be a list by region that has only the West.
        return any(not isinstance(step, SqlStep) or set(_groups(step)) <= named for step in own)
    if figure.kind == "change":
        return any(figure.groups <= set(_groups(step)) for step in own)
    return figure.groups <= set().union(*(
        groups for step in own if (groups := set(_groups(step))) <= figure.groups
    ))


def _merges(step: Step, mentions: Mentions) -> bool:
    """Whether one figure covers several periods of the question without keeping them apart."""
    if isinstance(step, CompareStep) or len(mentions.periods) < 2:
        return False
    short = any((period.end - period.start).days < 80 for period in mentions.periods)
    return "month" not in _groups(step) and ("quarter" not in _groups(step) or short)


def shows_sales(steps: Iterable[Step]) -> bool:
    """Whether any figure from our own tools is based on gross sales."""
    money = {"gross_sales_cents", "average_order_value_cents"}
    return any(
        not (isinstance(step, SqlStep) and step.meaning is None) and _measure(step) in money
        for step in steps
    )


def _typing_mistake(name: str, words: Sequence[str]) -> str:
    """The user's word that is probably this name, such as "wset" for "West"."""
    same_letters = [word for word in words if sorted(word) == sorted(name.lower())]
    return next(iter(same_letters or get_close_matches(name.lower(), words, 1, 0.75)), "")


def unused_words(question: str, context: Context, mentions: Mentions = Mentions()) -> list[str]:
    """Words that are neither ordinary nor found in the data. The answer does not reflect them."""
    _, rest = _filters(mentions.rest or question.lower(), context)
    names = [v.lower() for values in context.dimension_values.values() for v in values]
    words = re.findall(r"[^\W\d_][\w'’-]+", rest)
    return list(dict.fromkeys(
        word for word in words
        if word not in _ORDINARY and word.removesuffix("'s") not in _ORDINARY
        and not any(word[:4] == part[:4] for name in names for part in name.split() if len(word) > 3)
    ))


def keeps_meaning(before: str, after: str) -> bool:
    """Whether corrected SQL still has the same text values, such as dates and names."""
    values = r"'(?:[^']|'')*'"
    return sorted(set(re.findall(values, before))) == sorted(set(re.findall(values, after)))


def _periods(step: Step) -> set[Period]:
    if isinstance(step, CompareStep):
        return {step.prior, step.current}
    if isinstance(step, ShareStep):
        return {step.share.period} - {None}
    if isinstance(step, BreakdownStep):
        return {step.breakdown.period} - {None}
    return set(step.meaning.periods) if isinstance(step.meaning, MetricMeaning) else set()


def _groups(step: Step) -> tuple[str, ...]:
    if isinstance(step, CompareStep):
        return step.dimensions
    if isinstance(step, ShareStep):
        return (step.share.dimension,)
    if isinstance(step, BreakdownStep):
        return (step.breakdown.dimension,)
    return step.meaning.groups if isinstance(step.meaning, MetricMeaning) else ()


def _filters_of(step: Step) -> tuple[tuple[str, str], ...]:
    return step.meaning.filters if isinstance(step, SqlStep) and step.meaning else ()


def _ranked(step: Step) -> str:
    return step.meaning.ranked if isinstance(step, SqlStep) and step.meaning else ""


def _measure(step: Step) -> str:
    if isinstance(step, CompareStep):
        return step.metric
    if isinstance(step, ShareStep):
        return step.share.metric
    return step.meaning.metric if isinstance(step, SqlStep) and step.meaning else "gross_sales_cents"


def _sql_dates_fit(sql: str, periods: Sequence[Period]) -> bool:
    """Whether SQL compares dates with the start and end of each period, and with no others."""
    used = set(re.findall(r"20\d\d-\d\d-\d\d", sql))
    allowed: set[str] = set()
    for period in periods:
        last = period.end.fromordinal(period.end.toordinal() - 1)
        if period.start.isoformat() not in used or not {str(period.end), str(last)} & used:
            return False
        allowed |= {str(period.start), str(period.end), str(last)}
    # A bare year or month could be another date condition that we cannot check.
    other = re.search(r"'20\d\d(?:-\d\d)?'|\b20\d\d\b(?!-)", sql)
    return used <= allowed and not other


def _list(labels: Iterable[str]) -> str:
    *first, last = list(labels) or [""]
    return f"{', '.join(first)} and {last}" if first else last
