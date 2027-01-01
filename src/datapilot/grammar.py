"""The sentences that the offline planner understands from beginning to end.

A question is first reduced: each recognised period becomes ``P`` and each known
name becomes ``VR``, ``VI`` or ``VC`` (region, product, category). The rest must then
match one of the sentence forms below completely. Nothing is skipped, and a word
such as "in" counts only together with what it refers to. A question that does not
match could carry a condition the planner would drop, so it must not be answered.

The forms are deliberately few. Adding one is safe only if the planner applies
everything that it says.
"""

from __future__ import annotations

import re
from typing import Mapping, Sequence

# No marker may contain another, because the forms count them.
_VALUE_TOKENS = {"region": "VR", "product": "VI", "category": "VC"}


def _one(*options: str) -> str:
    return f"(?:{'|'.join(options)})"


def _maybe(*options: str) -> str:
    """An optional part, with the space after it."""
    return f"(?:{_one(*options)} )?"


def _list(item: str, joined: str = _one("and", ",", ", and")) -> str:
    """One or more items. The group is atomic, so a long list cannot be split in many ways."""
    return rf"(?>{item}\b(?: {joined} {item}\b)*)"


def _single(item: str, joined: str) -> str:
    """Refuse two separate mentions, such as "in 2024 ... in 2025"."""
    return f"(?!.*{item}(?! {joined} {item}).*{item})"


# What can be measured. The planner's metric patterns recognise the same phrases.
_SALES = "(?:gross )?sales"
_OTHER_MEASURE = _one(
    "units(?: sold)?", "quantity(?: sold)?", "number of orders", "order count",
    "average order value", "aov", "number of customers",
)
_MEASURE = _one(_SALES, _OTHER_MEASURE)
# What can be compared in every way, because its parts add up.
_ADDED_UP = _one(_SALES, "units(?: sold)?", "number of orders", "order count")

# Groups, filters and periods. Names joined in one list must be of one kind.
_DIMENSION = _one(
    "region", "regions", "product category", "product categories", "category", "categories",
    "product", "products",
)
_RANKED = _one(_DIMENSION, "customer", "customers")
# A month, quarter or customer is recognised only directly after "by", "per" or "each".
_BY = _one(
    _one("by", "per", "for each", "in each", "from each", "by each")
    + f" {_one('month', 'quarter', 'customer')}(?: {_one('and', ',', ', and')} {_DIMENSION})*",
    _one("by", "per", "for each", "in each", "from each", "by each", "across", "across all")
    + " " + _list(_DIMENSION),
)
_BY_DIMENSION = _one("by", "per", "for each", "in each", "across") + " " + _list(_DIMENSION)
_OR = _one("and", "or", ",", ", and", ", or")
_VALUES = _one(*(_list(token, _OR) for token in _VALUE_TOKENS.values()))
_FILTER = _one("in", "for", "from", "of", "on") + f" (?:the )?(?:VR customers|{_VALUES})"
_IN = _maybe("in", "for", "during", "of") + _maybe("the")
_AGAINST = _one("compared with", "compared to", "versus", "vs")
_WHEN = _IN + _list("P")
_ALL_DATES = _one("for all time", "for all dates", "for all recorded dates",
                  "for all available dates")
_TWO_PERIODS = _one(
    f"from (?:the )?P to (?:the )?P", "between (?:the )?P and (?:the )?P", f"{_IN}P {_AGAINST} (?:the )?P"
)


def _parts(*kinds: str) -> str:
    """Any number of complete parts, each optionally after a comma."""
    return f"(?: (?:, )?{_one(*kinds)})*"


_PLAIN_PARTS = _parts(_BY, _FILTER, _ALL_DATES, f"{_IN}P {_AGAINST} (?:the )?P", _WHEN)
_RANK_PARTS = _parts(_FILTER, _ALL_DATES, f"{_IN}P")
_CHANGE_PARTS = _parts(_BY_DIMENSION, _FILTER, _TWO_PERIODS, f"{_IN}P")
_SALES_CHANGE_PARTS = _parts(_BY_DIMENSION, _TWO_PERIODS, f"{_IN}P")

_BEFORE = (
    "(?:" + _one("the", "our", "total", "overall", "all", "P", f"P {_one('and', _AGAINST)} P",
                 f"{_VALUES}(?: 's)?") + " ){0,5}"
)
_THING = f"{_BEFORE}{_MEASURE}"
_SALES_THING = f"{_maybe('the', 'our')}{_maybe('total', 'overall')}{_ADDED_UP}"

_ASK = _maybe(
    _maybe("please", "can you", "could you")
    + _one("show", "show me", "give me", "list", "tell me", "calculate", "break down"),
    "please", _one("what", "how much") + " " + _one("was", "were", "is", "are"),
)
_COUNT = _one("[1-9][0-9]?", "two", "three", "four", "five", "ten")
_HIGH_OR_LOW = _one("highest", "most", "largest", "biggest", "lowest", "least", "fewest", "smallest")

_VERB = _one("change", "fall", "drop", "decline", "decrease", "increase", "grow", "rise")
_PAST = _one("changed", "fell", "dropped", "declined", "decreased", "increased", "grew", "rose")
_NOUN = _one("change", "fall", "drop", "decline", "decrease", "increase", "rise")
_DETAILS = "(?: [.?] " + _one(
    f"which {_list(_DIMENSION)} contributed (?:the )?most",
    f"break (?:the {_NOUN}|it) down by {_list(_DIMENSION)}",
) + ")?"

_ONE_WHEN = _single("P", _one("and", ",", ", and", _AGAINST))
_ONE_SPAN = _single("P", _one("to", "to the", "and", "and the", _AGAINST, f"{_AGAINST} the"))
_AT_MOST_ONE_PERIOD = "(?!.*P.*P)"
_TWO_OR_MORE_PERIODS = "(?=.*P.*P)"

_FORMS = (
    # "Show gross sales by region for Q3 2025", "Each region's sales in 2025"
    f"{_ONE_WHEN}{_ASK}{_BEFORE}{_maybe('monthly', 'quarterly')}{_THING}{_PLAIN_PARTS}",
    f"{_ONE_WHEN}{_ASK}each {_DIMENSION} 's {_MEASURE}{_PLAIN_PARTS}",
    # "How many orders were placed in Q1 2025?", "How many Headphones were sold?"
    f"{_ONE_WHEN}how many orders{_PLAIN_PARTS}"
    f"(?: {_one('were placed', 'were there', 'did we have', 'did we get')})?{_PLAIN_PARTS}",
    f"{_ONE_WHEN}how many units{_PLAIN_PARTS} {_one('were sold', 'did we sell')}{_PLAIN_PARTS}",
    f"{_ONE_WHEN}how many {_VALUES}{_PLAIN_PARTS} were sold{_PLAIN_PARTS}",
    f"{_ONE_WHEN}how many customers{_PLAIN_PARTS}"
    f"(?: {_one('placed an order', 'placed orders', 'ordered', 'were there', 'did we have')})?"
    f"{_PLAIN_PARTS}",
    # "How much did customers in the North spend on Electronics in 2025?"
    f"{_ONE_WHEN}how much did we sell{_PLAIN_PARTS}",
    f"{_ONE_WHEN}how much did (?:VR )?customers{_parts(_FILTER)} spend{_PLAIN_PARTS}",
    # "What were the top 3 products by gross sales in 2025?"
    f"{_AT_MOST_ONE_PERIOD}{_ASK}(?:the )?{_one('top', 'bottom', 'best', 'worst')} (?:{_COUNT} )?"
    f"{_RANKED}{_RANK_PARTS} (?:, )?by (?:the )?(?:total )?{_MEASURE}{_RANK_PARTS}",
    f"{_AT_MOST_ONE_PERIOD}{_ASK}(?:the )?{_one('best', 'worst')} selling {_RANKED}{_RANK_PARTS}",
    # "Which region had the highest gross sales in Q4 2025?"
    f"{_AT_MOST_ONE_PERIOD}which (?:{_COUNT} )?{_RANKED}{_RANK_PARTS} {_one('had', 'has', 'have')} "
    f"the {_HIGH_OR_LOW} (?:total )?{_MEASURE}{_RANK_PARTS}",
    f"{_AT_MOST_ONE_PERIOD}which (?:{_COUNT} )?{_RANKED}{_RANK_PARTS} sold the {_HIGH_OR_LOW}"
    f"(?: units)?{_RANK_PARTS}",
    f"{_AT_MOST_ONE_PERIOD}which (?:{_COUNT} )?customers{_RANK_PARTS} {_one('bought', 'spent')} the "
    f"{_one('most', 'least')}{_RANK_PARTS}(?: (?:, )?by {_MEASURE})?{_RANK_PARTS}",
    # "How did sales develop quarter by quarter in 2024?"
    f"{_AT_MOST_ONE_PERIOD}how did {_BEFORE}{_MEASURE} {_one('develop', 'change')} "
    f"{_one('by month', 'by quarter', 'month by month', 'quarter by quarter')}"
    f"{_parts(_FILTER, f'{_IN}P')}",
    # "Why did gross sales fall in Q4 2025 compared with Q3 2025? Which regions contributed most?"
    f"{_ONE_SPAN}{_one('how', 'why')} did {_SALES_THING}{_SALES_CHANGE_PARTS} {_VERB}"
    f"{_SALES_CHANGE_PARTS}{_DETAILS}",
    f"{_ONE_SPAN}{_one('how', 'why')} did {_THING}{_CHANGE_PARTS} {_VERB}{_CHANGE_PARTS}",
    f"{_ONE_SPAN}by {_one('what percent', 'how much')} did {_SALES_THING} {_VERB}"
    f"{_parts(_TWO_PERIODS, f'{_IN}P')}",
    f"{_ONE_SPAN}{_SALES_THING}{_SALES_CHANGE_PARTS} {_PAST}{_SALES_CHANGE_PARTS}{_DETAILS}",
    f"{_ONE_SPAN}{_ASK}the {_NOUN} in {_SALES_THING}{_SALES_CHANGE_PARTS}",
    # "Which regions drove the change in gross sales from 2024 to 2025?"
    f"{_ONE_SPAN}which {_list(_DIMENSION)} "
    f"{_one('drove', 'contributed most to', 'contributed the most to')} the {_NOUN} in "
    f"{_SALES_THING}{_parts(_TWO_PERIODS, f'{_IN}P')}",
    f"{_ONE_SPAN}which {_DIMENSION} had the {_one('largest', 'biggest')} "
    f"{_one('change', 'fall', 'drop', 'decline', 'decrease', 'increase', 'rise')} in "
    f"{_SALES_THING}{_parts(_TWO_PERIODS, f'{_IN}P')}",
    # "Compare gross sales by category between Q4 2024 and Q4 2025"
    f"{_TWO_OR_MORE_PERIODS}{_ONE_SPAN}(?:please )?compare {_THING}"
    f"{_parts(_BY_DIMENSION, _FILTER, _TWO_PERIODS, _WHEN)}(?: (?:, )?and show the overall change)?",
)

# Shares are always out of everything in one period, so nothing may qualify "sales".
_SHARE = _one("share", "shares", "percentage", "percentages", "percent", "proportion",
              "proportions", "fraction", "%")
_ALL_SALES = f"(?:{_one('the', 'our', 'total', 'overall', 'all', 'P')} ){{0,4}}{_one(_SALES, 'units(?: sold)?', 'orders')}"
_EACH = _one("each", "every") + f" {_DIMENSION}"
_GROUPS = _one(_EACH, "regions", "products", "product categories", "categories")
_SHARE_GROUP = _one(
    _one("by", "per") + f" {_DIMENSION}", _one("for", "from") + f" {_EACH}"
)
_SHARE_WHEN = f"(?: (?:, )?{_one(_ALL_DATES, f'{_IN}P')})?"
_GIVE = _one("account for", "make up", "represent", "contribute", "generate", "bring in", "have")
_GAVE = _one("accounted for", "made up", "represented", "contributed", "generated", "brought in")
_SHARE_ASK = _maybe(
    _maybe("please", "can you", "could you")
    + _one("show", "show me", "give", "give me", "list", "tell me", "calculate", "find"),
    "please", "what " + _one("is", "are", "was", "were"),
) + "(?:the )?"
_SHARE_FORMS = (
    # "What share of gross sales came from each region in Q3 2025?"
    f"what {_SHARE} of {_ALL_SALES}{_SHARE_WHEN} "
    f"{_one('came from', 'come from', 'comes from', 'was from', 'is from', 'was', 'is')} "
    f"{_EACH}(?: 's)?{_SHARE_WHEN}",
    # "What share of 2025 gross sales did each region account for?"
    f"what {_SHARE} of {_ALL_SALES}{_SHARE_WHEN} {_one('did', 'does', 'do')} {_GROUPS}"
    f"{_SHARE_WHEN} {_GIVE}{_SHARE_WHEN}",
    f"how much of {_ALL_SALES}{_SHARE_WHEN} , in {_one('percent', '%')} , "
    f"{_one('did', 'does', 'do')} {_GROUPS}{_SHARE_WHEN} {_GIVE}{_SHARE_WHEN}",
    # "Show the percentage of sales that each product generated in 2025"
    f"{_SHARE_ASK}{_SHARE} of {_ALL_SALES}{_SHARE_WHEN} that {_GROUPS} {_GAVE}{_SHARE_WHEN}",
    # "Share of sales by region", "Sales share by product", "Each region's share of sales"
    f"{_SHARE_ASK}{_SHARE} of {_ALL_SALES}{_SHARE_WHEN} "
    f"{_SHARE_GROUP}{_SHARE_WHEN}",
    f"{_SHARE_ASK}{_ALL_SALES} {_SHARE} {_one('by', 'per')} {_DIMENSION}{_SHARE_WHEN}",
    f"{_SHARE_ASK}{_EACH} 's {_SHARE} of {_ALL_SALES}{_SHARE_WHEN}",
)
_SHARE_QUESTION = re.compile(
    f"{_AT_MOST_ONE_PERIOD}(?!.*P.*{_ALL_DATES})(?:{_IN}P , )?{_one(*_SHARE_FORMS)}(?: please)?"
)

_CONSISTENT = "".join(_single(token, _OR) for token in _VALUE_TOKENS.values()) + (
    f"(?!.*P.*{_ALL_DATES})(?!.*{_ALL_DATES}.*P)"
)
_FIRST = f"(?:{_IN}P , (?!.*P)|{_FILTER} , )?"  # "In Q3 2025, show sales by region"
_QUESTION = re.compile(f"{_CONSISTENT}{_FIRST}{_one(*_FORMS)}(?: please)?")
# Only used to point out a word that appears in no form.
_WORDS = frozenset(re.findall(r"[a-z]+", _QUESTION.pattern))


def is_share_question(
    text: str, period: re.Pattern[str], names: Mapping[str, Sequence[str]]
) -> bool:
    """Whether the whole lowercase question asks for shares of all gross sales, units or orders."""
    return bool(_SHARE_QUESTION.fullmatch(" ".join(_tokens(_reduce(text, period, names)))))


def unsupported_part(
    text: str, period: re.Pattern[str], names: Mapping[str, Sequence[str]]
) -> str | None:
    """Return None if the whole lowercase question is understood.

    Otherwise return the first piece with an unknown word, or an empty text if every
    word is known but together they do not form a supported question.
    """
    reduced = _reduce(text, period, names)
    if _QUESTION.fullmatch(" ".join(_tokens(reduced))):
        return None
    known = _WORDS | {"P", *_VALUE_TOKENS.values(), ",", ".", "?", "!", "'s"}
    for piece in reduced.split():
        unknown = [token for token in _TOKEN.findall(piece)
                   if token not in known and not re.fullmatch("[1-9][0-9]?", token)]
        if unknown:
            # A reduced name or period inside the piece would be confusing to read.
            return unknown[0] if re.search("P|V[RIC]", piece) else piece.strip(".,?!")
    return ""


_TOKEN = re.compile(r"'s\b|\w+|[^\w\s]")


def _tokens(reduced: str) -> list[str]:
    tokens = _TOKEN.findall(reduced)
    while tokens and tokens[-1] in (".", "?", "!"):
        tokens.pop()
    return tokens


def _reduce(text: str, period: re.Pattern[str], names: Mapping[str, Sequence[str]]) -> str:
    """Replace periods and known names with their markers."""
    reduced = period.sub("P", text.replace("’", "'"))
    values = [(value.lower(), dimension) for dimension in _VALUE_TOKENS for value in names[dimension]]
    for value, dimension in sorted(values, key=lambda item: -len(item[0])):  # longest first
        if value not in reduced:
            continue
        reduced = re.sub(
            rf"\b{re.escape(value)}s?\b(?: {dimension}\b)?", _VALUE_TOKENS[dimension], reduced
        )
    return re.sub(r"[\"“”]", "", reduced).replace("best-selling", "best selling")
