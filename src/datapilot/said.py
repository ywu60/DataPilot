"""What the user's own messages fix in a conversation, found without the model.

The local model decides what the user means. This module only collects what cannot be doubted: the
dates, names, measures and groups that the user wrote, with later corrections applied. A plan that
leaves out or contradicts one of them is not run, whatever the model says that it understood.

It does not decide whether a question is clear, and it does not complete one. Wording that it does
not know is left to the model. A period in such wording is accepted only if the model quotes the
user's words for it, and the answer then shows how they were read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Iterable, Sequence

from datapilot.agent import Turn
from datapilot.datasets import Context
from datapilot.measures import cannot_split
from datapilot.offline import _UNAVAILABLE, _filters
from datapilot.periods import Mentions, PeriodQuestion, dates, find, period_spans, resolve
from datapilot.plan import MAX_STEPS, Period, Understanding
from datapilot.requested import GROUPS, NAMES, Figure, Request, read, requested

Name = tuple[str, str]  # a dimension and one of its values

REVENUE = re.compile(r"\b(?:revenues?|turnover|income)\b", re.I)
GROSS_SALES_ONLY = ("Revenue is not recorded, only gross sales: quantity times unit price, before taxes, refunds and "
                    "discounts. Do you want gross sales?")
WRITE = re.compile(
    r"\b(?:delete|erase|remove|truncate|overwrite|insert|update(?! (?:me|us)\b)|set(?= (?:all|every|each|the)\b))"
    r"\b(?:\W+\w+){0,4}?\W+"
    r"(?:orders?|rows?|records?|customers?|products?|tables?|databases?|prices?)\b"
    r"|\b(?:drop|alter|create) (?:the )?(?:table|database|view|index)\b"
)
# Things that people ask about and that this data does not record.
NOT_RECORDED = re.compile(
    r"\b(?:on-?line|off-?line|in-?store|stores|(?:by|per|each|which) store|web|website|channels?|wholesale|resellers?|"
    r"new customers?|returning|repeat customers?|loyal\w*|vip|members?|subscri\w+|b2b|b2c|"
    r"promot\w+|coupons?|campaigns?|marketing|advertis\w*|free|gifts?|"
    r"cash|cards?|credit|payments?|unpaid|shipped|delivered|deliver\w+|pending|cancel\w+|"
    r"weekdays?|weekends?|monday|tuesday|wednesday|thursday|friday|saturday|sunday|holidays?|"
    r"christmas|mornings?|evenings?|hours?|hourly|city|cities|country|countries|states?|"
    r"men|women|gender|age|ages|employees?|salespe\w+|reps?|suppliers?|brands?|colou?rs?|sizes?|"
    r"budgets?|targets?|goals?|quotas?|competitors?)\b"
)
EXCLUDES = re.compile(
    r"\b(?:exclud\w*|except\w*|without|other than|not including|not counting|apart from|"
    r"aside from|besides|ignoring|minus|but not|leav\w+ out|omit\w*|non)\b"
)
COUNT_OF_NAMES = re.compile(
    r"\b(?:how many|number of) (?:(?:different|distinct|unique|separate) )?(?:products?|regions?|categor(?:y|ies))\b"
    r"(?! (?:units|items))"
)

_YES = re.compile(r"^(?:(?:yes|yep|yeah|yup|sure|ok|okay|correct|right|exactly|please do|go ahead|of course|definitely|fine|"
                  r"(?:that's|that is|it is|it's) (?:right|correct|fine|ok|okay|it)|i do|please|thanks)\b[,.! ]*)+", re.I)
_NO = re.compile(r"^(?:no|nope|neither|not really)\b(?! longer)[,.! ]*", re.I)
_REPLACES = re.compile(r"\b(?:instead|rather|only|just|actually|sorry|correction|meant|change|switch|"
                       r"make (?:it|that)|not)\b", re.I)
_KEEPS = re.compile(r"\b(?:keep|still|also|as well|add|plus|too|both|compar\w*|versus|vs|against)\b", re.I)
_AGAINST = re.compile(  # "not", "instead of" and similar words directly before what is taken back
    r"(?:\bnot|\w+n't (?:mean|want|need)|\binstead of|\brather than|\bno longer|\bforget(?: about)?|(?:^|[.,;:!]\s*|\b(?:please|and|then|just|but)\s+)drop(?!\s+(?:in|from|for|of|by)\b)|\bskip|\bignore)\s+"
    r"(?:(?:the|in|for|from|of|year|by|any|number)\s+)*$", re.I)
_DROPS = re.compile(r"\b(?:without|leave|ignore|drop|skip|regardless|(?:doesn't|does not) matter|(?:don't|do not) need|"
                    r"never ?mind)\b", re.I)
_ALL_DATES = re.compile(
    r"\b(?:(?:all|any)(?: of)?(?: the| our| available| recorded)* (?:dates?|time|years|data|periods?)|"
    r"(?:the )?(?:whole|entire|full) (?:period|dataset|time)|everything)\b|^\W*all\W*$", re.I)
_VAGUE = re.compile(r"\b(?:recent(?:ly)?|latest|newest|lately|nowadays|currently|today|yesterday|so far|"
                    r"(?:this|last|current|previous|past|prior) \w+)\b", re.I)
_BARE_UNIT = re.compile(
    r"(?:(?:the|a|an|for|in|by|of|on|use|take|please|thanks|i|mean|want|just|only|instead|one|it|should|be)\b\W*)*"
    r"(?P<kind>(?:(?:latest|recent|most|newest|whole|full|complete|calendar) )*)(?P<unit>month|quarter|year)"
    r"(?: one)?(?:\W+(?:please|thanks|thank you|then|instead))*\W*", re.I)
_MEANT = re.compile(r"\b(?:i|we|you|they) (?:just |only |really |do )?mean[ts]?\b|\bwhat i mean(?:t)? is\b", re.I)
_EXPLAINED = re.compile(r"\s*\([^)]*\)|,? \b(?:ie|eg|that is|meaning|which (?:is|are|means))\b[^?]*", re.I)  # "gross sales, i.e. quantity times price"
_ELSE = re.compile(r",? ?\bor (?:something|anything|is it something|another \w+|a different \w+|some other \w+)(?: else| different)?\b", re.I)
_CORRECTING = re.compile(r"\b(?:change|switch|set|make)\b(?: \w+){0,3}? to\b|\bmake (?:it|that)\b|\bchange (?:it|that|this)\b", re.I)
_OVERALL = re.compile(r"\b(?:overall|in total|altogether|grand total)\b", re.I)
_EVERY_MEASURE = re.compile(r"\b(?:both|all|each|every|everything)\b", re.I)
_PART = re.compile(r"\b(?:spring|summer|autumn|winter|first (?:\w+ )?(?:days?|weeks?|months)|(?:early|late|mid)(?= 20\d\d|-20\d\d))\b")
_ABOUT_TIME = re.compile(  # a quoted period must have at least one such word
    r"\d|\b(?:days?|weeks?|fortnight|months?|monthly|quarters?|years?|annual|annum|spring|summer|autumn|winter|seasons?|"
    r"dates?|times?|periods?|since|until|beginning|start|end|ending|all|whole|entire|everything|ever|twenty|"
    r"january|february|march|april|may|june|july|august|september|october|november|december)\b", re.I)
_UNDECIDED = re.compile(r"\?|\b(?:or|maybe|perhaps|either|not sure|unsure|(?:don't|do not) know|no idea|whichever|whatever|which|"
                        r"what|how|(?:i|we) (?:think|guess)|probably|wrong)\b", re.I)
_ADDS = re.compile(r"\b(?:keep|still|also|as well|add|plus|too|both)\b", re.I)
_UNIT_WORD = re.compile(r"\b(month|quarter|year)\b", re.I)
_ASKS_WHEN = re.compile(r"\b(?:month|quarter|year|period|dates?|when|time)\b", re.I)
_BOUND = re.compile(r"\b(?:(?P<since>since|starting(?: in| from)?)|(?P<before>before|prior to)|(?P<after>after)|"
                    r"(?P<open>until|till|up to|through|by|(?:any|all|every)\b[^.]* but))\s+(?:(?:the|in|for|start of|beginning of)\s+)*$", re.I)
_ONWARDS = re.compile(r"^\s+(?:onwards?|and (?:later|after|since))\b", re.I)
_BOUND_WORDS = re.compile(r"\b(?:since|starting|before|prior|after|onwards?|later)\b", re.I)
_SEVERAL = re.compile(r"\b(?:half|part|first|last|final|since|until|from|to|between|\d{1,2}|two|three|four|five|six|"
                      r"seven|eight|nine|ten|eleven|twelve)\b", re.I)
_MEASURES = (  # from specific to general
    (re.compile(r"\b(?:average order values?|aov)\b", re.I), "average_order_value_cents"),
    (re.compile(r"\b(?:(?:number|count) of )?customers\b|\bcustomer count\b", re.I), "customers"),
    (re.compile(r"\b(?:(?:number|count) of )?orders\b|\border count\b", re.I), "orders"),
    (re.compile(r"\b(?:number of )?units(?: sold)?\b", re.I), "units"),
    (re.compile(r"\b(?:gross )?sales\b", re.I), "gross_sales_cents"),
)
_GROUP_WORD = re.compile(r"\b(region|category|categories|product|customer|month|quarter)s?\b", re.I)


class Unsettled(Exception):
    """The user's own words leave something open, or ask for what is not recorded."""

    def __init__(self, action: str, message: str, choices: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.action, self.choices = action, choices


class Mismatch(Unsettled):
    """The plan differs from the user's words. The model may try once more before the user is asked."""


@dataclass(frozen=True)
class Said:
    """The conditions that every plan for this conversation must meet."""

    messages: tuple[str, ...]  # what the user wrote
    text: str  # the same in lower case, without what was taken back or is settled
    mentions: Mentions
    names: tuple[Name, ...]
    dropped: tuple[Name, ...]  # names that a later message replaced or took back
    measures: tuple[str, ...]
    request: Request  # the figures of the first message
    added: tuple[Figure, ...]  # figures and groups that later messages name; groups may be larger
    excludes: bool
    notes: tuple[str, ...]
    limits: tuple[Name, ...] = ()  # names that a follow-up limits the earlier answer to

    @property
    def added_groups(self) -> frozenset[str]:
        return frozenset().union(*(figure.groups for figure in self.added))


@dataclass(frozen=True)
class _Reply:
    text: str  # with what "yes" agreed to, and without what was taken back
    asked: str
    yes: bool
    corrects: bool
    names: tuple[Name, ...]
    dropped: tuple[Name, ...]
    measures: tuple[str, ...]
    no_measures: tuple[str, ...]
    no_groups: frozenset[str]
    follows: bool = False  # it changes a question that was answered


def plain(text: str) -> str:
    return " ".join(text.replace("’", "'").split())


def quoted(words: str, messages: Iterable[str]) -> bool:
    """Whether the user really wrote these words."""
    words = plain(words).lower().strip(" .,!?\"'")
    return bool(words) and any(words in plain(message).lower() for message in messages)


def known_words(message: str, context: Context) -> dict[str, str]:
    """Words of one message that can mean only one thing, with that meaning: dates, "by month", "top 5"."""
    text, known = plain(message), {}
    for start, end in period_spans(text):
        if len(found := _named(text[start:end], context)) == 1:
            known[text[start:end]] = found.pop().label
    for match in re.finditer(r"\b(month|quarter)ly\b|\b(?:by|per|each|every) (region|product|category|customer|month|quarter)\b", text, re.I):
        known[match[0]] = f"split by {(match[1] or match[2]).lower()}"
    for match in re.finditer(r"\b(?:(top|best)|worst|bottom) (\d{1,2})\b", text, re.I):
        known[match[0]] = f"rank {'highest' if match[1] else 'lowest'}, top {match[2]}"
    return known


def after_follow_up(question: str, turns: Sequence[Turn], context: Context) -> tuple[tuple[str, ...], dict[int, str]]:
    """The dates that count after a follow-up, and the older messages without the dates that it replaces.

    "And Q4?" after "sales in Q3 2025" gives 2025-Q4 and "sales in". The checks read the messages in the same
    way. Both are empty if our own reading is not sure.
    """
    texts = [_first(_MEANT.sub(" ", plain(question)), context)[0]]
    try:
        for turn in turns:
            texts.append(_reply(turn, texts, context).text)
        mentions = _mentions(texts, [question, *(turn.reply for turn in turns)], context, Understanding(""))
    except (PeriodQuestion, Unsettled):
        return (), {}
    periods = sorted({*mentions.periods, *([mentions.prior] if mentions.prior else [])})
    messages = [question, *(turn.reply for turn in turns)]
    cut = {i: " ".join(text.split()) for i, text in enumerate(texts[:-1])
           if period_spans(plain(messages[i])) and not period_spans(text)}
    return tuple(period.label for period in periods), cut if periods else {}


def asks_about_the_future(message: str, context: Context) -> str:
    """Our reason for not answering, if a message asks for a forecast."""
    try:
        find(plain(message), context)
    except PeriodQuestion as reason:
        return str(reason) if reason.action == "refuse" and "forecast" in str(reason) else ""
    return ""


def already_settled(question: str, turns: Sequence[Turn], context: Context, understood: Understanding) -> str:
    """The reply that surely settled the detail that the model asks for once more.

    "" if there is any doubt: a vague, partial or undecided reply may well need the same question again.
    """
    open_measure = understood.missing == "measure"
    if not turns or not open_measure and understood.missing != "period":
        return ""
    own = next((i for i in reversed(range(len(turns))) if _names_one(turns[i], open_measure)), None)
    if own is None or any(_UNDECIDED.search(turn.reply) for turn in turns[own:]):
        return ""
    about = [turn.understood.missing if turn.understood else "" for turn in turns[:own + 1]]
    if understood.missing not in about and not any(
            (requested(turn.asked) or REVENUE.search(turn.asked)) if open_measure else _ASKS_WHEN.search(turn.asked)
            for turn in turns[:own + 1]):
        return ""  # it was not asked before
    texts = [_first(_MEANT.sub(" ", plain(question)), context)[0]]
    replies = []
    try:
        for turn in turns:
            replies.append(_reply(turn, texts, context))
            texts.append(replies[-1].text)
        if open_measure:
            request, _, measures = _figures(_check_measures(texts[0], replies, []), replies, Mentions(()), "agent")
            settled = len(measures) == 1 and not request.unclear
        else:
            mentions = _mentions(texts, [question, *(turn.reply for turn in turns)], context, Understanding(""))
            # A change needs two periods, so one date may leave the other open.
            request = read(" . ".join(texts), False, False)
            settled = len(mentions.periods) == 1 and (
                mentions.one_before or not request.contrasts and all(f.kind != "change" for f in request.figures))
    except (PeriodQuestion, Unsettled):
        return ""
    return plain(turns[own].reply) if settled else ""


def _names_one(turn: Turn, measure: bool) -> bool:
    """Whether a reply names a recorded measure, or a period."""
    text = plain(turn.reply)
    if measure:
        return any(pattern.search(text) for pattern, _ in _MEASURES)
    return bool(period_spans(text) or _BARE_UNIT.fullmatch(text) and _ASKS_WHEN.search(turn.asked))


def group_names(text: str) -> list[str]:
    """The groups that a text names, such as region and month."""
    return [group for group, pattern in GROUPS.items() if pattern.search(text.lower())]


def collect(question: str, turns: Sequence[Turn], context: Context, mode: str, understood: Understanding) -> Said:
    """Read all messages. Raises ``Unsettled`` or ``PeriodQuestion`` if a plan cannot be accepted yet."""
    messages = (question, *(turn.reply for turn in turns))
    for message in messages:
        if WRITE.search(plain(message).lower()):
            raise Unsettled("refuse", "DataPilot only reads data; it cannot change or delete it.")
    first, first_names, excluded = _first(_MEANT.sub(" ", plain(question)), context)
    texts, replies = [first], []
    for turn in turns:
        reply = _reply(turn, texts, context)
        replies.append(reply)
        texts.append(reply.text)

    notes: list[str] = []
    _check_recorded(first, replies, notes)
    mentions = _mentions(texts, messages, context, understood)
    first = _check_measures(first, replies, notes)
    names = _merge_names(first_names, replies)
    excludes = excluded or _excludes(first, first_names, replies)
    if excludes and (latest := next((i for i, r in reversed(list(enumerate(replies))) if r.names), None)) is not None:
        if not any(EXCLUDES.search(r.text.lower()) or r.dropped for r in replies[latest:]):
            dimensions = {dimension for dimension, _ in replies[latest].names}  # it names what to include instead
            names = _merge_names(tuple(n for n in first_names if n[0] not in dimensions), replies[latest:])
            excludes = False
    request, added, measures = _figures(first, replies, mentions, mode)
    ever = (*first_names, *(name for reply in replies for name in (*reply.names, *reply.dropped)))
    dropped = tuple(dict.fromkeys(name for name in ever if name not in names))
    return Said(messages, " . ".join(texts).lower(), mentions, names, dropped, measures, request, added, excludes,
                (*notes, *mentions.notes), tuple(n for n in names if any(r.follows and n in r.names for r in replies)))


# Single messages

def _first(text: str, context: Context) -> tuple[str, tuple[Name, ...], bool]:
    """The first message. "2024, not 2025" takes a date back only if another one is named."""
    cut, gone = _take_back(text, period_spans(text))
    if gone and period_spans(cut):
        text = cut
    every = _names(text, context)
    cut, gone = _take_back(text, _name_spans(text, every))
    left = _names(cut, context)
    dropped = [name for name in every if name not in left]
    if all(any(dimension == other for other, _ in left) for dimension, _ in dropped):
        return cut, left, False
    return text, every, True  # "every region, not West" leaves a part out


def _reply(turn: Turn, before: list[str], context: Context) -> _Reply:
    text = plain(turn.reply)
    yes, no = _YES.match(text), _NO.match(text)
    rest = text[(yes or no).end():] if yes or no else text
    corrects = bool(no or _REPLACES.search(rest))
    keeps = bool(_KEEPS.search(rest))
    # "And 2024?" after an answer replaces the period, and "also orders" adds to what was asked.
    # "Compare that with 2024" keeps the earlier period, because _KEEPS has that word too.
    follows = turn.asked_by == "answer" and not _ADDS.search(rest)
    corrects = corrects or follows

    rest, old_dates = _take_back(rest, period_spans(rest))
    if not period_spans(rest) and (bare := _BARE_UNIT.fullmatch(rest)) and _asks_for_dates(before, turn.asked, context):
        complete = "complete " if re.search("whole|full|complete", bare["kind"], re.I) else ""
        rest = f"the latest {complete}{bare['unit'].lower()}"
    rest, _ = _take_back(rest, [m.span() for m in _VAGUE.finditer(rest)])  # "not last year, ..."
    dated = bool(period_spans(rest) or _ALL_DATES.search(rest))
    if old_dates or dated and corrects and not keeps:
        taken = {found for words in old_dates for found in _named(words, context)}
        for i, earlier in enumerate(before):
            for start, end in reversed(period_spans(earlier)):
                if (dated and corrects and not keeps) or _named(earlier[start:end], context) <= taken:
                    before[i] = earlier = f"{earlier[:start]} {earlier[end:]}"

    every = _names(rest, context)
    rest, _ = _take_back(rest, _name_spans(rest, every))
    names = _names(rest, context)
    rest, no_measures = _take_back(rest, [m.span() for p, _ in _MEASURES for m in p.finditer(rest)])
    rest, no_groups = _take_back(rest, [m.span() for m in _GROUP_WORD.finditer(rest)])
    clean = _CORRECTING.sub(" ", _MEANT.sub(" ", rest))
    if yes and (offered := _offered(turn.asked, clean, context)):
        clean = f"{offered}. {clean}"
        names = _names(clean, context)
    return _Reply(
        clean, turn.asked, bool(yes), corrects and not keeps, names, tuple(n for n in every if n not in names),
        _known(requested(clean)),
        tuple(dict.fromkeys(column for words in no_measures for p, column in _MEASURES if p.search(words))),
        frozenset(_singular(m[1]) for words in no_groups for m in _GROUP_WORD.finditer(words)),
        follows,
    )


def _offered(asked: str, rest: str, context: Context) -> str:
    """What a "yes" agrees to: the one date, measure, group or name that our question offered."""
    asked = _EXPLAINED.sub("", re.sub(r"\b(i)\.(e)\.|\b(e)\.(g)\.", r"\1\2\3\4", plain(asked)))
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", asked) if s.endswith("?")]
    question = _ELSE.sub(" ", _MEANT.sub(" ", " ".join(sentences)))
    if re.search(r"\bor\b", question, re.I):
        return ""
    parts = []
    measures, groups, names = requested(question), group_names(question), _names(question, context)
    if len(measures) == 1 and not requested(rest):
        parts.append(NAMES[measures[0]])
    if len(groups) == 1 and not group_names(rest):
        parts.append(f"by {groups[0]}")
    spans = period_spans(question)
    if spans and not period_spans(rest) and len({frozenset(_named(question[a:b], context)) for a, b in spans}) == 1:
        parts.append(f"in {question[slice(*spans[-1])]}")
    if len(names) == 1 and not _names(rest, context):
        parts.append(f"for {names[0][1]}")
    return " ".join(parts)


def _asks_for_dates(before: list[str], asked: str, context: Context) -> bool:
    if re.search(r"\b(?:by|per|each|every|split|group\w*)\b", asked, re.I):
        return False
    try:
        return not find(" . ".join(before), context).periods and bool(_ASKS_WHEN.search(asked))
    except PeriodQuestion as reason:
        return reason.action == "clarify"


def _take_back(text: str, spans: Sequence[tuple[int, int]]) -> tuple[str, list[str]]:
    """Cut what directly follows "not" or "instead of"."""
    gone = []
    for start, end in sorted(set(spans), reverse=True):
        if end <= len(text) and (against := _AGAINST.search(text[:start])):
            gone.append(text[start:end])
            text = f"{text[:against.start()]} {text[end:]}"
    return text, gone


def _names(text: str, context: Context) -> tuple[Name, ...]:
    return tuple(_filters(text.lower(), context)[0])


def _name_spans(text: str, names: Iterable[Name]) -> list[tuple[int, int]]:
    return [m.span() for _, value in names for m in re.finditer(rf"\b{re.escape(value)}s?\b", text, re.I)]


def _named(words: str, context: Context) -> set[Period]:
    try:
        return set(find(words, context).periods)
    except PeriodQuestion:
        return set()


def _known(columns: Iterable[str]) -> tuple[str, ...]:
    return tuple(column for column in columns if column != "other_average")


def _singular(noun: str) -> str:
    return "category" if noun.lower() == "categories" else noun.lower()


# The whole conversation

def _merge_names(first: tuple[Name, ...], replies: Iterable[_Reply]) -> tuple[Name, ...]:
    names = list(first)
    for reply in replies:
        names = [name for name in names if name not in reply.dropped]
        if reply.corrects:
            dimensions = {dimension for dimension, _ in reply.names}
            names = [name for name in names if name[0] not in dimensions]
        names += [name for name in reply.names if name not in names]
    return tuple(names)


def _excludes(first: str, names: tuple[Name, ...], replies: Sequence[_Reply]) -> bool:
    """Whether a part is to be left out, as in "without the West". No tool of ours can do that."""
    if EXCLUDES.search(first.lower()) and not _agreed(NOT_RECORDED.search(first.lower()), replies):
        return True
    known = set(names)
    for reply in replies:
        if set(reply.dropped) - known:  # "but not the West", which was never asked for
            return True
        if EXCLUDES.search(reply.text.lower()) and (reply.names or not _DROPS.match(reply.text)):
            return True
        known |= {*reply.names, *reply.dropped}
    return False


def _agreed(condition: re.Match[str] | None, replies: Iterable[_Reply]) -> bool:
    """Whether the user accepts figures without a condition that the data does not record."""
    return condition is not None and any(
        _DROPS.search(reply.text) or reply.yes and (condition[0] in reply.asked.lower() or "without" in reply.asked.lower())
        for reply in replies)


def _check_recorded(first: str, replies: Sequence[_Reply], notes: list[str]) -> None:
    for i, text in enumerate((first, *(reply.text for reply in replies))):
        later = replies[i:]
        if match := _UNAVAILABLE.search(text.lower()):
            if not any(reply.measures for reply in later):
                raise Unsettled("refuse", (
                    f"The data does not record {match[0]}. It covers gross sales, orders, units, customers, "
                    "products and regions."))
            notes.append(f"The data does not record {match[0]}, so it is not shown.")
        if match := NOT_RECORDED.search(text.lower()):
            if not _agreed(match, later):
                raise Unsettled("clarify", (
                    f"The data does not record anything about “{match[0]}”, so nothing was calculated. "
                    "Do you want the figures without that condition?"), ("Yes", "No"))
            notes.append(f"The data does not record anything about “{match[0]}”. As you agreed, the figures do not "
                         "take it into account.")


def _check_measures(first: str, replies: Sequence[_Reply], notes: list[str]) -> str:
    """Ask about "revenue" and "how many products" until a reply names a recorded measure."""
    for i, text in enumerate((first, *(reply.text for reply in replies))):
        before = requested(first)
        meant = next((r.measures for r in replies[i:] if set(r.measures) - set(before) or "gross_sales_cents" in r.measures), ())
        if (match := REVENUE.search(text)) and "gross sales" not in text.lower():
            if not meant:
                raise Unsettled("clarify", GROSS_SALES_ONLY, ("Yes", "No"))
            notes.append(f"“{match[0]}” is shown as {_list(NAMES[m] for m in meant)}, as you said.")
            if i == 0:
                wanted = _list(NAMES[column] for column in meant)
                first = REVENUE.sub(wanted, first)
        if match := COUNT_OF_NAMES.search(text.lower()):
            if not any(reply.measures for reply in replies[i:]):
                group = next(name for name in ("product", "region", "category") if name[:6] in match[0])
                raise Unsettled("clarify", (
                    f"DataPilot counts orders, units and customers, so it cannot answer “{match[0]}”. "
                    f"Do you want the units sold by {group}?"), ("Yes",))
            if i == 0:
                first = f"{first[:match.start()]} {first[match.end():]}"
    return first


def _figures(
    first: str, replies: Sequence[_Reply], mentions: Mentions, mode: str
) -> tuple[Request, tuple[Figure, ...], tuple[str, ...]]:
    """The figures of the first message, and what later messages add to them or change."""
    several = len(mentions.periods) > 1
    request, measures = _by_sentence(first, several, mentions.one_before), list(requested(first))
    groups = set(group_names(first))
    added: list[Figure] = []
    for reply in replies:
        own = read(reply.text, several, False)
        figures, new = list(request.figures), [m for m in reply.measures if m not in measures]
        said_groups = group_names(reply.text)
        settles = bool(reply.measures or said_groups or any(f.kind != "amount" for f in own.figures))
        taken_back = reply.no_measures
        if reply.follows:
            figures, kind_changes = _follow(figures, own, said_groups)
            request, settles = replace(request, figures=tuple(figures)), settles and not kind_changes
            if reply.measures:
                taken_back = tuple(m for m in measures if m not in reply.measures)
        for column in taken_back:  # "orders, not sales" keeps the groups
            other = new[0] if len(new) == 1 else None
            figures = [replace(f, column=other) if f.column == column and other else f for f in figures
                       if f.column != column or other]
            measures = [m for m in measures if m != column]
        if reply.no_groups or said_groups and reply.corrects:
            gone = reply.no_groups or {g for f in figures for g in f.groups}
            figures = [replace(f, groups=f.groups - gone) for f in figures]
            groups -= set(gone)
        request = replace(request, figures=tuple(figures))
        replaced = len(measures) > MAX_STEPS[mode] or request.unclear in ("kinds", "ranking") or _unsupported(request)
        if reply.measures and replaced:
            measures = []
            request = replace(request, figures=tuple(
                replace(f, column=reply.measures[0]) for f in request.figures) if _unsupported(request) else ())
        measures += [m for m in reply.measures if m not in measures]
        if settles and request.unclear:
            request = Request((), contrasts=request.contrasts)
            if _EVERY_MEASURE.search(reply.text) and said_groups and not reply.measures:
                request = replace(request, figures=tuple(Figure(m, frozenset(said_groups)) for m in measures))
            else:
                added += [Figure("", frozenset({group})) for group in sorted(groups)]
        if own.unclear and settles:
            request = replace(request, unclear=own.unclear)
        elif len(reply.measures) > 1 or _OVERALL.search(reply.text):
            request = replace(request, figures=(*request.figures, *own.figures))
        elif not (reply.follows and kind_changes):
            added += own.figures
        groups |= set(said_groups)
    return request, tuple(dict.fromkeys(added)), tuple(column for column in NAMES if column in measures)


def _follow(
    figures: list[Figure], own: Request, groups: Sequence[str]
) -> tuple[list[Figure], bool]:
    """The figures after a follow-up that asks for another kind of answer, such as "top 3" or "as shares"."""
    asked = [figure for figure in own.figures if figure.kind != "amount"]
    if not asked:
        # "By region" after "top 3 products" wants the whole list.
        return [replace(f, kind="amount", count=0) if groups and f.kind in ("highest", "lowest") else f
                for f in figures], False
    before = {column for figure in figures if (column := figure.column)}
    kept = frozenset().union(*(figure.groups for figure in figures))
    column = before.pop() if len(before) == 1 else ""
    return [replace(f, column=f.column or column, groups=f.groups or kept) for f in asked], True


def _by_sentence(text: str, several: bool, one_before: bool) -> Request:
    """Read the sentences one by one if each is clear. Groups belong to the measures of their sentence."""
    whole = read(text, several, one_before)
    parts = [part for part in re.split(r"(?<=[.!?])\s+", text) if part.strip(" .!?")]
    if whole.unclear != "groups" and (len(parts) < 2 or len(requested(text)) < 2):
        return whole
    read_parts = [read(part, several, one_before) for part in parts]
    if len(parts) < 2 or any(part.unclear for part in read_parts) or sum(bool(requested(part)) for part in parts) < 2:
        return whole
    figures = tuple(dict.fromkeys(figure for part in read_parts for figure in part.figures))
    return Request(figures, contrasts=any(part.contrasts for part in read_parts))


def _unsupported(request: Request) -> bool:
    return any(f.kind in ("share", "change") and bool(cannot_split(f.column, f.groups)) for f in request.figures)


# Dates

def _mentions(texts: list[str], messages: Sequence[str], context: Context, understood: Understanding) -> Mentions:
    """The dates that all messages fix together. Vague words count until a later message settles them."""
    texts = list(texts)
    while True:
        try:
            mentions = find(" . ".join(texts), context)
            break
        except PeriodQuestion as reason:
            if reason.action != "clarify" or not reason.ask or reason.ask.slot != "period" or not reason.ask.words:
                raise
            at = _where(texts, reason.ask.words)
            if at is None:
                raise
            if any(period_spans(text) or _ALL_DATES.search(text) for text in texts[at[0] + 1:]):
                i, start, end = at
                texts[i] = f"{texts[i][:start]} {texts[i][end:]}"
                continue
            # No later message has a date that we know. The model may quote one in other words.
            found = _read_by_model(understood, messages[at[0] + 1:], context)
            if not found:
                raise
            return replace(_as_read(found), rest=" . ".join(texts).lower())
    if not mentions.periods:
        if _ALL_DATES.search(" . ".join(texts)):
            return mentions
        if found := _read_by_model(understood, messages, context):
            return replace(_as_read(found), rest=mentions.rest)
        if match := _PART.search(" . ".join(texts).lower()):
            raise _exact_dates(match[0])
        return mentions
    if len(mentions.periods) == 1 and not mentions.one_before:
        mentions = _bounded(mentions, texts, context)
    if match := _PART.search(mentions.rest):  # "the summer of 2025", "the first nine months of 2025"
        found = _read_by_model(understood, messages, context)
        inside = [p for p in found if any(p != n and n.start <= p.start and p.end <= n.end for n in mentions.periods)]
        if len(mentions.periods) != 1 or len(found) != 1 or not inside:
            raise _exact_dates(match[0])
        return replace(_as_read(found), rest=mentions.rest)
    return mentions


def _bounded(mentions: Mentions, texts: Sequence[str], context: Context) -> Mentions:
    """The exact dates of "since 2024" or "before 2025", up to the first or last date of the data."""
    for text in texts:
        for start, end in period_spans(text):
            bound, onwards = _BOUND.search(text[:start]), _ONWARDS.match(text[end:])
            if not bound and not onwards:
                continue
            (period,), words = mentions.periods, f"{bound[0] if bound else ''}{text[start:end]}{onwards[0] if onwards else ''}"
            first, last = context.first_date, context.last_date + timedelta(days=1)
            if onwards or bound["since"]:
                wanted = Period(period.start, last)
            elif bound["before"]:
                wanted = Period(first, period.start)
            elif bound["after"]:
                wanted = Period(period.end, last)
            else:
                raise _exact_dates(words.strip())
            if wanted.start >= wanted.end:
                raise PeriodQuestion("refuse", f"There is no data for “{words.strip()}”. The data covers "
                                               f"{context.first_date} to {context.last_date}.")
            note = f"“{words.strip()}” means {dates(wanted)} here, because the data covers {first} to {context.last_date}."
            return replace(mentions, periods=(wanted,), notes=(*mentions.notes, note),
                           rest=_BOUND_WORDS.sub(" ", mentions.rest))
    return mentions


def _where(texts: Sequence[str], words: str) -> tuple[int, int, int] | None:
    for i, text in enumerate(texts):
        if match := re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text, re.I):
            return i, *match.span()
    return None


def _exact_dates(words: str) -> PeriodQuestion:
    return PeriodQuestion("clarify", f"“{words}” does not say which days are meant. Please name the first and the last "
                                     "day or month.")


def _read_by_model(understood: Understanding, messages: Sequence[str], context: Context) -> dict[Period, str]:
    """Periods that the model read in words that the user wrote and that we do not know."""
    found: dict[Period, str] = {}
    for term in understood.periods:
        words = plain(term.words)
        if (term.means in ("unclear", "all") or not quoted(words, messages) or not _ABOUT_TIME.search(words)
                or requested(words) or _names(words, context) or _VAGUE.fullmatch(words.strip(" .,!?"))):
            return {}
        period = resolve(term.means, context)
        units = {unit.lower() for unit in _UNIT_WORD.findall(words)}
        months = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month if period else 0
        if period is None or len(units) == 1 and not _SEVERAL.search(words) and months != {
                "month": 1, "quarter": 3, "year": 12}[units.pop()]:
            return {}
        if any(named != {period} for a, b in period_spans(words) if (named := _named(words[a:b], context))
               and not _PART.search(words.lower())):
            return {}
        found[period] = words
    return found


def _as_read(found: dict[Period, str]) -> Mentions:
    return Mentions(tuple(sorted(found)), notes=tuple(
        f"The model read “{words}” as {period.label} ({dates(period)}). DataPilot could not check that wording itself."
        for period, words in found.items()))


def _list(labels: Iterable[str]) -> str:
    *first, last = list(labels) or [""]
    return f"{', '.join(first)} and {last}" if first else last

