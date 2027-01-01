"""Dates for plans from a local model: the model names a period, and this code works it out.

Nothing here depends on today's date. "Recent" or "latest" counts from the end of the dataset:
- the latest quarter is the latest complete calendar quarter;
- the latest year or month is the calendar year or month of the last date, even if the data covers
  only part of it, and the answer then says so. The "latest complete year" is fully covered.
"Last year" or "this quarter" does depend on today's date, so DataPilot asks what is meant.

"The quarter before" or "the same quarter a year earlier" counts from the period that the question
names. Its exact dates are worked out here, and a plan may compare with no other period.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from datapilot.datasets import Context
from datapilot.offline import _MONTHS, _PERIOD_TEXT, _month_start, _periods, _quarter, _Unanswerable
from datapilot.plan import Ask, Period, PlanError

LATEST, BEFORE_LATEST = "latest_quarter", "quarter_before_latest"
_DAY = r"20[0-9]{2}-[0-9]{2}-[0-9]{2}"
# What a model may write. Nothing else is accepted, so it never has to calculate an end date.
PERIOD_PATTERN = (
    f"all|{LATEST}|{BEFORE_LATEST}|latest_(complete_)?(year|month)|(year|month)_before_latest|20[0-9]{{2}}|20[0-9]{{2}}-Q[1-4]|20[0-9]{{2}}-(0[1-9]|1[0-2])|"
    f"{_DAY} to {_DAY}"
)

_UNIT = "(?:day|week|month|quarter|year)"
_IN_DATA = r"(?:(?:in|of) (?:(?:the|our|your) )?(?:data|dataset|records)|(?:that )?(?:you|we) (?:have|hold|got)|available|on record)"
LATEST_UNIT = re.compile(  # "latest quarter", "most recent full year available", "last month in the data"
    r"\b(?:the )?(?:(?:most recent|recent|latest|newest)"
    r"(?P<kind>(?: (?:complete|completed|full|calendar|whole|available)){0,2}) "
    rf"(?P<unit>quarter|year|month)(?:'s)?\b(?![- ]to[- ]date\b|[- ](?:over|on|by)[- ](?:year|quarter|month)\b)(?: {_IN_DATA}\b)?(?! of)"
    rf"|last (?P<last>quarter|year|month) {_IN_DATA}\b)"
)
_LAST_OF_YEAR = re.compile(r"\b(?:last|final) quarter (?:of |in )?(20\d\d)\b")
_HALF = re.compile(r"\b(?:(first|second) half (?:of |in )?|h([12]) (?:of )?)(20\d\d)\b")
_SIZES = {"month": 1, "quarter": 3, "half": 6, "year": 12}
_BEFORE = r"(?:just |right |immediately |directly )?(?:before|earlier|prior(?: to)?|preceding)\b(?! last\b)"
_ONE_BEFORE = re.compile(  # "the quarter before it", "the previous year", "the same quarter a year earlier"
    r"\b(?P<article>the |an? |one |its )?(?:"
    r"same (?P<same>month|quarter|half|period|time) (?:(?:of|in|from|during) )?(?:the |an? |one )?"
    rf"(?:(?:previous|prior|preceding|last) (?P<same_last>month|quarter|half|year)|(?P<same_ago>month|quarter|half|year) (?:ago\b|{_BEFORE}))"
    r"|(?:(?:immediately|directly) )?(?:previous|prior|preceding|earlier) (?P<previous>one|period|day|week|month|quarter|half|year)"
    rf"|(?P<before>one|period|day|week|month|quarter|half|year) {_BEFORE})(?!\w)"
    r"(?: (?:it|that|this)\b)?"
)
_SAME_OF = re.compile(r"\b(?:the )?same (?P<same>month|quarter|half|period|time) (?:(?:of|in|from|during) )?(?P<year>20\d\d)\b")
_OVER = re.compile(r"\b(?:(?P<unit>year|quarter|month)[- ](?:over|on)[- ](?P=unit)|(?P<short>yoy|qoq))\b")
_FAR_BEFORE = re.compile(  # "two years earlier", "the year before last", "Q4 of the previous year"
    rf"\b(?:q[1-4]|(?:first|second|third|fourth|last|final) (?:quarter|half)|{'|'.join(_MONTHS)}) (?:(?:of|in|from) )?(?:the )?"
    rf"(?:(?:previous|prior|preceding|last) year\b|year {_BEFORE})|"
    rf"\b(?:\d+|two|three|four|five|six|several|a few|a couple of) (?:day|week|month|quarter|half|year)s (?:ago\b|{_BEFORE})|"
    r"\b(?:month|quarter|year) before last\b"
)
_RELATIVE = re.compile(
    rf"\b(?:this|last|current|previous|past|prior|recent|latest|newest)(?: \w+)? {_UNIT}s?\b|"
    r"\b(?:today|yesterday|nowadays|currently|right now|lately|recently|ytd|mtd|qtd)\b|"
    rf"\b(?:year|month|quarter|week)[- ]to[- ]date\b|\b{_UNIT}s? ago\b|\bso far\b|"
    r"\b(?:most recent|recent|latest|newest)\b"
)
_FUTURE = re.compile(rf"\b(?:tomorrow|tonight|(?:next|coming|upcoming)(?: \w+)? {_UNIT}s?)\b")
_RANGE = re.compile(r"\b(?:through|thru|until|till|to)\b|[-–]")


class PeriodQuestion(Exception):
    """The dates are unclear or not covered. The message is ours and ready to show."""

    def __init__(self, action: str, message: str, ask: Ask | None = None) -> None:
        super().__init__(message)
        self.action, self.ask = action, ask


@dataclass(frozen=True)
class Mentions:
    """The periods that a question names, found without the model."""

    periods: tuple[Period, ...] = ()
    latest: bool = False
    one_before: bool = False  # "the quarter before it"
    prior: Period | None = None  # the exact dates of that, if ``periods`` does not have them yet
    range_word: bool = False
    rest: str = ""  # the question without these words
    notes: tuple[str, ...] = ()


def latest_complete_quarter(context: Context) -> Period | None:
    """The last calendar quarter with every day inside the dataset's dates, if there is one."""
    day = context.last_date + timedelta(days=1)  # the first day that is not covered
    quarter = _before(_quarter(day.year, (day.month + 2) // 3))
    return quarter if quarter.start >= context.first_date else None


def _before(period: Period) -> Period:
    """The calendar quarter before a date."""
    last = period.start - timedelta(days=1)
    return _quarter(last.year, (last.month + 2) // 3)


def latest(unit: str, context: Context, complete: bool = False, words: str = "") -> Period:
    """The latest quarter, year or month of the dataset. See the top of this file."""
    last = context.last_date
    if unit == "quarter":
        period = latest_complete_quarter(context)
    else:
        end = last + timedelta(days=1)
        if unit == "year":
            period = Period(date(last.year, 1, 1), date(last.year + 1, 1, 1))
            if complete and period.end > end:
                period = Period(date(last.year - 1, 1, 1), period.start)
        else:
            period = Period(last.replace(day=1), _month_start(last.year, last.month + 1))
            if complete and period.end > end:
                period = Period((period.start - timedelta(days=1)).replace(day=1), period.start)
        if complete and period.start < context.first_date:
            period = None
    if period is None:
        raise PeriodQuestion(
            "clarify",
            f"The data covers {context.first_date} to {context.last_date}, which contains no "
            f"complete {unit}. Which dates do you mean?",
            Ask("period", words),
        )
    return period


def dates(period: Period) -> str:
    return f"{period.start} to {period.end - timedelta(days=1)}"


def resolve(text: str, context: Context) -> Period | None:
    """Turn a period that the model named into dates. None means all dates."""
    if not re.fullmatch(PERIOD_PATTERN, text):
        raise PlanError("a period must be named in one of the listed ways")
    if text == "all":
        return None
    if text in (LATEST, BEFORE_LATEST):
        quarter = latest("quarter", context)
        period = quarter if text == LATEST else _before(quarter)
    elif text.startswith("latest_"):
        period = latest(text.rpartition("_")[2], context, "complete" in text)
    elif text == "year_before_latest":
        year = latest("year", context).start.year
        period = Period(date(year - 1, 1, 1), date(year, 1, 1))
    elif text == "month_before_latest":
        start = latest("month", context).start
        period = Period((start - timedelta(days=1)).replace(day=1), start)
    elif len(text) == 4:
        period = Period(date(int(text), 1, 1), date(int(text) + 1, 1, 1))
    elif "Q" in text:
        period = _quarter(int(text[:4]), int(text[-1]))
    elif " to " in text:
        try:
            first, last = (date.fromisoformat(part) for part in text.split(" to "))
        except ValueError:
            raise PlanError("a period contains a date that does not exist") from None
        if first > last:
            raise PlanError("a period must end after it starts")
        period = Period(first, last + timedelta(days=1))
    else:
        start = date(int(text[:4]), int(text[5:]), 1)
        period = Period(start, (start + timedelta(days=31)).replace(day=1))
    check_coverage(period, context)
    return period


def check_coverage(period: Period, context: Context) -> None:
    if period.end <= context.first_date or period.start > context.last_date:
        raise PeriodQuestion(
            "refuse",
            f"There is no data for {period.label}. The data covers {context.first_date} to "
            f"{context.last_date}.",
        )


def coverage_note(period: Period, context: Context) -> str:
    """Say so if the data covers only part of a period."""
    if period.start >= context.first_date and period.end <= context.last_date + timedelta(days=1):
        return ""
    return (
        f"The data covers only part of {period.label}: it runs from {context.first_date} to "
        f"{context.last_date}."
    )


def find(question: str, context: Context) -> Mentions:
    """Find the periods in a question, and ask about any that depend on today's date."""
    text = " ".join(question.lower().replace("’", "'").split())
    periods: list[Period] = []
    notes: list[str] = []

    text = _LAST_OF_YEAR.sub(r"q4 \1", text)
    for match in _HALF.finditer(text):
        year, second = int(match[3]), "second" in match[0] or match[2] == "2"
        periods.append(Period(date(year, 7, 1), date(year + 1, 1, 1)) if second
                       else Period(date(year, 1, 1), date(year, 7, 1)))
    text = _HALF.sub(" ", text)

    def recent(match: re.Match[str]) -> str:
        unit = match["unit"] or match["last"]
        complete = unit == "quarter" or bool(re.search("complete|full|whole", match["kind"] or ""))
        period = latest(unit, context, complete, match[0])
        kind = "latest complete calendar" if complete else "latest calendar"
        notes.append(
            f"The {'most recent' if unit == 'quarter' else 'latest'} {unit} means {period.label} "
            f"({dates(period)}): the {kind} {unit} in this dataset, not the {unit} of today's date."
        )
        if unit == "quarter":
            periods.append(period)
            return " "
        # Written as a date, so that "Q3 of the latest year" is one period.
        return f" {_MONTHS[period.start.month - 1]} {period.start.year} " if unit == "month" else f" {period.start.year} "

    text, found_latest = LATEST_UNIT.subn(recent, text)
    notes = list(dict.fromkeys(notes))
    same_of = list(_SAME_OF.finditer(text))
    relations: list[re.Match[str]] = []
    if periods or _PERIOD_TEXT.search(_SAME_OF.sub(" ", text)):
        if far := _FAR_BEFORE.search(text):
            raise _name_both(far[0])
        relations = [*_ONE_BEFORE.finditer(text), *_OVER.finditer(text)]
        text = _ONE_BEFORE.sub(" ", _SAME_OF.sub(" ", text))
    if _FUTURE.search(text):
        raise PeriodQuestion("refuse", "DataPilot describes recorded sales and does not forecast.")
    if match := _RELATIVE.search(text):
        raise _needs_anchor(match[0], context)
    try:
        named = _periods(text, context, notes)
    except _Unanswerable as reason:
        raise PeriodQuestion(reason.action, str(reason)) from None
    years = ("yq_year", "q_year", "m_year", "may_year", "year")
    if any(not any(match[name] for name in years) for match in _PERIOD_TEXT.finditer(text)):
        # "Q3 sales by region, 2025": the year belongs to the quarter and is not a second period.
        named = [p for p in named if (p.end - p.start).days < 360]
    found = sorted({*periods, *named})
    if relations and same_of:
        raise _name_both(relations[0][0])
    if same_of and relations == [] and found:
        found = _with_same(found, same_of)
    prior = _prior(found, relations, question) if relations else None
    for period in (*found, *filter(None, [prior])):
        check_coverage(period, context)
    notes += filter(None, (coverage_note(period, context) for period in (*found, *filter(None, [prior]))))
    return Mentions(tuple(found), bool(found_latest), bool(relations), prior, bool(_RANGE.search(text)),
                    _PERIOD_TEXT.sub(" ", text), tuple(notes))


def _months(period: Period) -> int | None:
    """The length of a calendar month, quarter, half or year. None for any other dates."""
    if period.start.day != 1 or period.end.day != 1:
        return None
    months = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month
    return months if months in _SIZES.values() and (period.start.month - 1) % months == 0 else None


def _earlier(period: Period, months: int) -> Period:
    """The same calendar dates some months earlier, for a period of whole months."""
    start, end = (_month_start(day.year - 2, day.month + 24 - months) for day in (period.start, period.end))
    return Period(start, end)


def _with_same(found: list[Period], matches: list[re.Match[str]]) -> list[Period]:
    """Add the period in "Q4 2025 and the same quarter of 2024"."""
    for match in matches:
        size = _months(found[-1]) if len(found) == 1 else None
        if size is None or size == 12 or _SIZES.get(match["same"], size) != size:
            raise _name_both(match[0])
        years = found[0].start.year - int(match["year"])
        start, end = (date(day.year - years, day.month, 1) for day in (found[0].start, found[0].end))
        found = sorted({found[0], Period(start, end)})
    return found


def _prior(found: list[Period], relations: list[re.Match[str]], question: str) -> Period | None:
    """The period that "the year before" and similar words mean, counted from the latest one named.

    None if the question names that period as well. Asks if the words can mean two things.
    """
    words = relations[0][0].strip()
    size = _months(found[-1]) if found else None
    if size is None:
        raise _name_both(words)
    meant = set()
    for match in relations:
        group = match.groupdict()
        same = group.get("same")
        unit = (group.get("same_last") or group.get("same_ago") or group.get("previous") or group.get("before")
                or group.get("unit") or {"yoy": "year", "qoq": "quarter"}.get(group.get("short") or ""))
        step = size if unit in ("one", "period") else _SIZES.get(unit or "")
        if step is None or _SIZES.get(same or "", size) != size or same and step < size:
            raise _name_both(words)
        shifted = same or "short" in group or (group.get("article") or "").strip() in ("a", "an", "one")
        if step != size and not (shifted and step > size):
            both = _meanings(found[-1], step, size)
            if len(found) != 2 or found[0] not in both:  # the user may have named one of them
                raise _two_meanings(match[0].strip(), found[-1], both)
            meant.add(found[0])
            continue
        meant.add(_earlier(found[-1], step))
    if len(meant) > 1 or len(found) > 2 or len(found) == 2 and found[0] not in meant:
        raise _name_both(words)
    return None if len(found) == 2 else meant.pop()


def _name_both(words: str) -> PeriodQuestion:
    return PeriodQuestion(
        "clarify",
        f"It is not clear which dates “{words}” means here. Please name that period, for example Q3 2025. "
        "DataPilot compares two periods at a time.",
        Ask("period", words),
    )


def _meanings(anchor: Period, step: int, size: int) -> tuple[Period, Period]:
    """"Q4 2025 and the year before" can mean Q4 2024 or all of 2024."""
    first = (anchor.start.month - 1) // step * step + 1  # of the longer period around the anchor
    around = Period(date(anchor.start.year, first, 1), _month_start(anchor.start.year, first + step))
    return _earlier(anchor, max(step, size)), _earlier(around, step)


def _two_meanings(words: str, anchor: Period, both: tuple[Period, Period]) -> PeriodQuestion:
    names = [_spoken(period) for period in both]
    return PeriodQuestion(
        "clarify",
        f"“{words}” can mean two things here. Do you want to compare {anchor.label} with "
        f"{names[0] or both[0].label} or with {names[1] or both[1].label}?",
        Ask("period", words, tuple(map(str, names)) if all(names) else ()),
    )


def _spoken(period: Period) -> str | None:
    """A name that ``find`` reads as exactly this period."""
    size = _months(period)
    if size == 12:
        return str(period.start.year)
    if size == 3:
        return f"Q{(period.start.month + 2) // 3} {period.start.year}"
    return f"{_MONTHS[period.start.month - 1].capitalize()} {period.start.year}" if size == 1 else None


def period_spans(text: str) -> list[tuple[int, int]]:
    """Where a question names its periods. Every match is whole, such as "Q3 2025"."""
    lowered, spans = text.lower(), []
    for pattern in (LATEST_UNIT, _LAST_OF_YEAR, _HALF, _PERIOD_TEXT):
        for match in pattern.finditer(lowered):
            if all(match.end() <= start or match.start() >= end for start, end in spans):
                spans.append(match.span())
    return sorted(spans)


def _needs_anchor(words: str, context: Context) -> PeriodQuestion:
    vague = re.search("recent|latest|newest|lately", words)
    reason = (f"“{words}” is not exact enough. This data ends on {context.last_date}. " if vague else
              f"“{words}” depends on today's date, but this data ends on {context.last_date}. ")
    units = ["month", "quarter", "year"] if latest_complete_quarter(context) else ["month", "year"]
    single = re.fullmatch(r"(?:this|last|current|previous|past|prior) (month|quarter|year)", words)
    if single and single[1] in units:
        unit = single[1]
        return PeriodQuestion(
            "clarify",
            f"{reason}Do you mean the latest {unit} in the data, {latest(unit, context).label}?",
            Ask("period", words, ("Yes",)),
        )
    *first, last = (f"{unit} ({latest(unit, context).label})" for unit in units)
    return PeriodQuestion(
        "clarify",
        f"{reason}Do you mean the latest {', '.join(first)} or {last}? You can also name other dates.",
        Ask("period", words, tuple(f"Latest {unit}" for unit in units)),
    )


def fits(used: set[Period], mentions: Mentions, comparing: bool) -> bool:
    """Whether a plan's periods are the ones in the question: no more, no fewer."""
    named = set(mentions.periods)
    if used == named:
        return True
    if not named or not used:
        return False
    first, last = min(named), max(named)
    if comparing and len(used) == 2 and len(named) == 1:
        if mentions.prior:
            return used == {first, mentions.prior}
        # "Why did sales fall in Q4 2025?" leaves the earlier period to the planner: the one before,
        # or the same one a year earlier.
        size = _months(first)
        return size is not None and max(used) == first and min(used) in (_earlier(first, size), _earlier(first, 12))
    if not comparing and len(used) == 1 and len(named) > 1:
        joined = all(a.end == b.start for a, b in zip(sorted(named), sorted(named)[1:]))
        return next(iter(used)) == Period(first.start, last.end) and (joined or mentions.range_word)
    return False
