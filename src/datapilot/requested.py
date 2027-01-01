"""Finds which figures a question asks for, so that a plan cannot silently leave one out.

"Gross sales for orders in Q4" asks for sales only: "orders" just says what the sales belong to.
"Gross sales and orders in Q4" asks for two measures. If that is unclear, the word counts as a
request, because a needless question is better than an incomplete answer.

A figure is a measure with its groups: "sales by region and orders by category" asks for two, and
"sales by category and orders by region" for two others. It also has a kind: the amount itself, a
share, a change between two periods, or a ranking. Some sentences allow more than one
pairing, such as "sales by region and orders". ``read`` then says so, and DataPilot asks.

Words are matched with patterns, so unusual wording can still be missed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# In the order in which they are listed in messages.
NAMES = {
    "gross_sales_cents": "gross sales",
    "orders": "number of orders",
    "units": "units sold",
    "customers": "number of customers",
    "average_order_value_cents": "average order value",
    "other_average": "another kind of average",  # no tool has it, so no plan can cover it
}
_WORDS = {"sales": "gross_sales_cents", "orders": "orders", "units": "units", "customers": "customers",
          "aov": "average_order_value_cents", "other": "other_average"}

_EXTRA = (r"(?:(?:the|our|all|any|total|overall|recorded|distinct|unique|different|individual|separate|"
          r"combined|actual|customer|customers?'s?|sales|both|also|just|those|these) )*")
_COUNT = r"(?:how many(?: of)?|(?:total )?(?:numbers?|count|volume|quantity) of|#(?: of)?|no\. of) "
_AND = re.compile(
    r"\s*(?:[&+/;:]|\b(?:as well as|along with|alongside|together with|in addition to|plus|with|or)\b)\s*"
)
_SAME = ((re.compile(r"\b(?:purchases|transactions)\b"), "orders"), (re.compile(r"\b(?:buyers|shoppers)\b"), "customers"),
         (re.compile(r"\b(?:avg|mean)\b"), "average"),
         # "Customers with the most orders" asks who they are, not how many there are.
         (re.compile(r"\b((?:(?:\d+|two|three|four|five|ten) )?customers) and (?=the (?:most|fewest|highest|lowest|largest|biggest|smallest|least)\b)"),
          r"which \1 had "))
# Phrases with one clear meaning. Each is replaced by a mark such as "@orders". Order matters.
_PHRASES = tuple((re.compile(pattern), mark) for pattern, mark in (
    (r"\baverage (?:order|basket|cart|ticket)(?: (?:value|size|amount|worth))?\b(?!s)|\baovs?\b|"
     r"\baverage (?:value|size|amount|worth) (?:of|per|for) (?:an |each |every |our |the |all )?orders?\b|"
     r"\b(?:average )?(?:gross )?(?:sales|spend(?:ing)?) per order\b|"
     r"\border (?:is |was )?worth on average\b|\border values? on average\b", "aov"),
    (r"\b(?:total |combined |overall )?(?:(?:amount|value) sold|order values?|value of " + _EXTRA + r"orders)\b", "sales"),
    (r"\b(?:unit sales|units? (?:count|volume|numbers?|totals?)|quantit(?:y|ies)(?: (?:sold|ordered))?(?! of orders)|"
     r"(?:items|pieces) (?:sold|ordered|bought))\b|\b" + _COUNT + _EXTRA + r"(?:units?|items|pieces)\b", "units"),
    (r"\b" + _COUNT + _EXTRA + r"orders\b|\border (?:count|volume|numbers?|totals?)\b", "orders"),
    (r"\b" + _COUNT + _EXTRA + r"(?:customers|people)\b|\bcustomer (?:count|volume|numbers?|totals?)\b", "customers"),
    # "How many Headphones did we sell" asks for units.
    (r"\bhow many (?!@)(?=[^,@]*\b(?:sold|sell|bought|buy|ordered)\b)", "units"),
    (r"\bhow much\b(?=[^,@]*\b(?:sell|sold|spen[dt]|earn\w*|ma[dk]e|money|br(?:ing|ought)|t(?:ake|ook)|generated?)\b)", "sales"),
    (r"\b(?:gross )?sales\b(?! (?:data|database|dataset|records?|tables?|team|orders?)\b)|"
     r"\bspen[dt]\b|\bearn(?:ed|ings)?\b|\bmoney\b", "sales"),
    (r"\b(?:average|avg|mean|median)\b(?= )", "other"),
))
_NOUN = re.compile(r"(?<!@)\b(orders|units|customers)\b")
_BUYS = re.compile(r"\b(?:buy|bought|spen[dt]|purchased?|ordered|placed?|pay|paid|g[eo]t|contributed?|generated?)\b")
_NUMBER = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|dozen)"
_ABOUT = re.compile(  # "sales for orders", "units sold to customers"
    r"(?<!\w)(?:placed?|made|for|from|to|in|on|by|across|among|within|through|over|than|per|"
    r"(?:@sales|@units|@orders|@customers|value|list|part|most|some|which|each|one) of) $"
)
_ONE_OF = re.compile(r"\b(?:which|what|who|each|every|top|best|worst|(?!fewest|highest|lowest)\w+est) $")


RANKS = "top|best|biggest|largest|highest|lowest|worst|smallest|bottom|weakest|strongest|fewest|most|least"
_EVERY = r"\b(?:by|per|each|every|across|which|what|split|between)(?: (?:the|all|our|product))?"
GROUPS = {
    "region": re.compile(rf"{_EVERY} regions?\b|\bregional(?:ly)?\b"),
    "category": re.compile(rf"{_EVERY} categor(?:y|ies)\b"),
    "product": re.compile(rf"{_EVERY} products?\b(?! categor)"),
    "customer": re.compile(
        rf"\b(?:by|per|each|every|which|who|{RANKS})(?: \w+)? customers?\b"
        r"|\bwho (?:are|were|is|was|bought|spent|ordered)\b"
    ),
    "month": re.compile(r"\bmonthly\b|\b(?:by|per|each|every|which|what) month\b"),
    "quarter": re.compile(r"\bquarterly\b|\b(?:by|per|each|every|which|what) quarter\b"),
}
# No tool can group by these, so a plan never covers them and DataPilot asks.
GROUPS.update({
    "year": re.compile(r"\b(?:by|per|each|every) year\b"),
    "week": re.compile(r"\bweekly\b|\b(?:by|per|each|every) week\b"),
    "day": re.compile(r"\bdaily\b|\b(?:by|per|each|every) day\b"),
})
# Group words that count only if a question has several measures, a ranking or a comparison,
# because there a missed group could not be noticed otherwise.
_LOOSE = {
    "region": re.compile(r"\bregions\b|\bregion[- ](?:level|wise|breakdown|split)\b"),
    "category": re.compile(r"\bcategories\b|\bcategory[- ](?:level|wise|breakdown|split)\b"),
    "product": re.compile(r"\bproducts\b|\bproduct[- ](?:level|wise|breakdown|split)\b"),
}
# "By region and category": the second group has no "by" of its own.
_ANOTHER = re.compile(
    r"(?:,? and|,) (?:(?:by|per|each|every|which|the) )*"
    r"(region|category|categories|product|customer|month|quarter|year|week|day)s?\b(?!(?: total)? @| \d)"
)
_OVERALL_BEFORE = re.compile(r"\b(?:overall|company-?wide|grand total) (?:total )?$")
_OVERALL_AFTER = re.compile(r"^(?: sold)? (?:overall|in total|altogether|in all|as a whole)\b(?! (?:by|per|for each)\b)")
_AND_OVERALL = re.compile(
    r"(?:\band|,) (?:also )?(?:the |an |a )?(?:overall|in total|altogether|(?:grand |overall )?totals?)"
    r"(?: totals?| figures?)?(?= (?:for|in|during|over)\b|[?.!,]|$)"
)


# What kind of answer is wanted. Without any of these words, it is the amount or number itself.
_SHARE_VERB = re.compile(
    r"(?:^|\b(?:please|you|to|and|me|let's) )share\b(?! (?:of|by|per)\b)|\bshare (?:with|me|us|the|our|your|all)\b"
)
_PART = re.compile(r"\b(?:shares?|proportions?|portions?|fractions?|slices?|ma(?:ke|kes|de) up|(?:relative to|out of) the (?:\w+ )?total)\b")
_PERCENT = re.compile(r"\b(?:percent(?:ages?)?|per cent|pct)\b|%")
_CHANGE = re.compile(
    r"\b(?:why|chang\w*|f[ae]ll(?:s|en|ing)?|drop\w*|declin\w*|decreas\w*|increas\w*|grow\w*|grew|ris(?:e|es|en|ing)|"
    r"rose|improv\w*|develop\w*|evolv\w*|trend\w*|gain\w*|los[et]|shr[iau]nk\w*|up and down|down and up|"
    r"(?:go|goes|went|gone|going|was|were|is|are|sales) (?:up|down))\b"
)
# These mean a change only if the question names two periods. "Compare regions" does not.
_COMPARE = re.compile(
    r"\b(?:compar\w*|versus|vs|against|relative to|differ\w*|than|more|less|fewer|higher|lower|better|worse|bigger|"
    r"larger|smaller|stronger|weaker)\b"
)
_SORTED = re.compile(  # an order for the whole list, not a ranking
    rf"\b(?:from )?(?:the )?(?:{RANKS}) to (?:the )?(?:{RANKS})\b|\b(?:{RANKS})(?: ones?)? first\b"
)
_LISTED = re.compile(r"\b(?:rank(?:s|ed|ing)?|sort(?:s|ed|ing)?)\b")  # "rank regions" wants the whole list
_LOWEST = "worst|lowest|smallest|bottom|weakest|fewest|least|poorest"
_RANK = re.compile(rf"(?<!at )(?<!at the )\b(?:{RANKS}|greatest|leading|poorest)\b(?! (?:of|way)\b)")
_SIZE = r"(?!20\d\d\b)(\d{1,4}|one|two|three|four|five|six|seven|eight|nine|ten|dozen)"
_SIZES = {word: size for size, word in enumerate("one two three four five six seven eight nine ten".split(), 1)}
_SIZES["dozen"] = 12
_DIMENSION = r"(region|category|categories|product|customer|month|quarter)"
_RANKED_NOUN = re.compile(  # "top 3 products", "best selling product", "highest sales month"
    rf"^(?:[- ]{_SIZE})?(?:[- ](?!(?:by|in|and|for|per|of|on)\b)\w+)?(?: @\w+)? {_DIMENSION}s?\b"
)
_SIZED_NOUN = re.compile(rf"\b{_SIZE} (?:region|categor|product|customer)(?:s|y|ies)\b")
_NTH = re.compile(rf"\b(?:second|third|fourth|fifth|\d+(?:nd|rd|th))[- ](?:{RANKS})\b")


@dataclass(frozen=True)
class Figure:
    """One requested figure: a measure, its groups and the kind of answer."""

    column: str  # empty if the question names no measure
    groups: frozenset[str] = frozenset()  # empty means the overall figure
    kind: str = "amount"  # or "share", "change", "highest", "lowest"
    count: int = 0  # for a ranking: how many entries, or 0 if the question does not say


@dataclass(frozen=True)
class Request:
    figures: tuple[Figure, ...] = ()
    unclear: str = ""  # "groups", "kinds" or "ranking" if the question can be read in several ways
    contrasts: bool = False  # it compares things other than periods, such as two regions


@dataclass(frozen=True)
class _Word:
    position: int
    kind: str  # "group", "measure", "total", "overall", "surely overall", "highest" or "lowest"
    name: str = ""
    count: int = 0


def requested(question: str) -> tuple[str, ...]:
    """The measures that a question asks for, as column names."""
    found = {_WORDS[word] for word in re.findall(r"@(\w+)", _marked(question))}
    return tuple(column for column in NAMES if column in found)


def read(question: str, several_periods: bool = False, one_before: bool = False) -> Request:
    """Find each requested figure, with its groups and its kind.

    Three forms of groups are understood: after their measures ("sales and orders by region, units
    by product"), before them ("monthly sales"), and measures marked as overall. Shares and changes
    are understood for one measure at a time. Any other combination is unclear.
    """
    marked = _marked(question)
    listed = bool(_LISTED.search(marked) or _SORTED.search(marked))
    text = _SHARE_VERB.sub(" ", _SORTED.sub(" ", marked))
    ranks = _ranks(text)
    compares = bool(_COMPARE.search(text))
    groups = _group_words(text, listed or bool(ranks) or compares or len(requested(question)) > 1)
    measures = _measure_words(text)
    columns = list(dict.fromkeys(word.name for word in measures))
    column = columns[0] if columns else ""

    part, percent = _PART.search(text), _PERCENT.search(text)
    change = one_before or bool(_CHANGE.search(text.replace("@", ""))) or compares and several_periods
    if change and not part and any(word.name in ("month", "quarter") for word in groups):
        change = percent is not None  # amounts by month already show how sales developed
    share = bool(part or percent and not change)
    if share and change or (share or change) and len(columns) > 1:
        return Request(unclear="kinds")
    if _NTH.search(text):
        return Request(unclear="ranking")

    names = frozenset(word.name for word in groups)
    and_overall = bool(_AND_OVERALL.search(text))
    if share or change:
        # Shares are listed from the largest down, and a comparison names the largest changes.
        if any(rank.count > 1 or share and rank.kind == "lowest" for rank in ranks):
            return Request(unclear="ranking")
        return Request((Figure(column, names, "share" if share else "change"),))
    if len(columns) > 1:
        if ranks and (and_overall or not groups):
            return Request(unclear="ranking")
        if not groups:
            return Request(tuple(Figure(name) for name in columns), contrasts=compares)
        return _pair(sorted([*groups, *measures], key=lambda word: word.position), ranks, and_overall)

    alone = len(measures) > 1 and any("overall" in word.kind or word.kind == "total" for word in measures)
    if ranks:
        # "Sales by product and the best region" asks for two things.
        later = [rank for rank in ranks if measures and " and " in text[measures[-1].position: rank.position]]
        if len(names) > 1 or and_overall or alone or later:
            return Request(unclear="ranking")
        return Request(_ranked(column, names, ranks))
    if not names:
        # A group that we did not recognize could be wanted, so do not insist on the overall figure.
        loose = any(pattern.search(text) for pattern in _LOOSE.values())
        return Request((Figure(column),) if column and not loose else (), contrasts=compares)
    figures = [Figure(column, names)] + [Figure(column)] * (and_overall or alone)
    return Request(tuple(figures), contrasts=compares)


def _group_words(text: str, loose: bool) -> list[_Word]:
    found = [
        _Word(rank.start(), "group", _singular(noun[2]))
        for rank in _RANK.finditer(text) if (noun := _RANKED_NOUN.match(text[rank.end():]))
    ]
    for group, pattern in GROUPS.items():
        for match in pattern.finditer(text):
            found.append(_Word(match.start(), "group", group))
            end = match.end()
            while more := _ANOTHER.match(text, end):
                found.append(_Word(more.start(1), "group", _singular(more[1])))
                end = more.end()
        if loose and group in _LOOSE:
            found += [_Word(match.start(), "group", group) for match in _LOOSE[group].finditer(text)]
    return found


def _singular(noun: str) -> str:
    return "category" if noun == "categories" else noun


def _measure_words(text: str) -> list[_Word]:
    found = []
    for match in re.finditer(r"@(\w+)", text):
        before, after = text[: match.start()], text[match.end():]
        kind = "measure"
        if _OVERALL_AFTER.search(after):
            kind = "surely overall"
        elif _OVERALL_BEFORE.search(before):
            kind = "overall"
        elif before.endswith("total "):
            kind = "total"
        found.append(_Word(match.start(), kind, _WORDS[match[1]]))
    return found


def _ranks(text: str) -> list[_Word]:
    """Each ranking word, with the number of entries it asks for."""
    found = []
    sized = [(match.start(), match[1]) for match in _SIZED_NOUN.finditer(text)]
    for match in _RANK.finditer(text):
        near = re.search(rf"\b{_SIZE} $", text[: match.start()]) or re.match(rf"[- ]{_SIZE}\b", text[match.end():])
        # "Which two regions had the most": the number stands with the group.
        size = near[1] if near else min(sized, key=lambda s: abs(s[0] - match.start()))[1] if sized else "0"
        kind = "lowest" if re.fullmatch(_LOWEST, match[0]) else "highest"
        found.append(_Word(match.start(), kind, count=_SIZES.get(size) or int(size)))
    return found


def _ranked(column: str, groups: frozenset[str], ranks: list[_Word]) -> tuple[Figure, ...]:
    """One figure for each direction. "Top and bottom 3" means three of each."""
    given = {rank.count for rank in ranks if rank.count}
    sizes = {kind: {rank.count for rank in ranks if rank.kind == kind and rank.count} or given
             for kind in dict.fromkeys(rank.kind for rank in ranks)}
    # Two numbers for one direction cannot both be met, so no plan will fit and DataPilot asks.
    return tuple(Figure(column, groups, kind, size) for kind in sizes for size in sorted(sizes[kind]) or [0])


def _pair(words: list[_Word], ranks: list[_Word], and_overall: bool) -> Request:
    """Pair several measures with their groups and rankings."""
    figures: list[Figure] = []
    # Take out the overall figures first. "Overall sales and orders by region" can mean two things,
    # so the word is clear only at the end, as in "sales by region and overall orders".
    rest = [word for word in words if word.kind != "surely overall"]
    overall = [word for word in words if word.kind == "surely overall"]
    while rest and (rest[-1].kind == "overall" or rest[-1].kind == "total" and len(rest) > 1
                    and rest[-2].kind in ("group", "overall", "total") and rest[0].kind != "group"):
        overall.append(rest.pop())
    if any(word.kind == "overall" for word in rest):
        return Request(unclear="groups")
    figures += [Figure(word.name) for word in overall]

    runs: list[list[_Word]] = []  # alternating groups and measures
    for word in rest:
        if not runs or (runs[-1][0].kind == "group") != (word.kind == "group"):
            runs.append([])
        runs[-1].append(word)
    # Unclear: "sales by region and orders", and "total units and sales by region".
    if not runs or len(runs) % 2 or any(len({word.kind for word in run}) > 1 for run in runs):
        return Request(unclear="groups")
    left = list(ranks)
    for first, second in zip(runs[::2], runs[1::2]):
        groups, measures = (first, second) if first[0].kind == "group" else (second, first)
        names = frozenset(word.name for word in groups)
        own = [rank for rank in left if rank.position < second[-1].position]
        left = [rank for rank in left if rank not in own]
        if own and (len(names) > 1 or own[-1].position > measures[0].position):
            return Request(unclear="ranking")  # such as "sales and the most orders by region"
        for word in measures:
            figures += _ranked(word.name, names, own) if own else [Figure(word.name, names)]
    if left:
        return Request(unclear="ranking")
    if and_overall:
        figures += [Figure(figure.column) for figure in figures if figure.groups]
    return Request(tuple(dict.fromkeys(figures)))


def _marked(question: str) -> str:
    """The question with each requested measure replaced by a mark."""
    text = " ".join(question.lower().replace("’", "'").split())
    text = _AND.sub(" and ", text).replace("by-", "by ").replace("per-", "per ")
    text = text.replace("most recent", "recent")  # a date, not a ranking
    for pattern, word in _SAME:
        text = pattern.sub(word, text)
    for pattern, mark in _PHRASES:
        text = pattern.sub(lambda m, mark=mark: f"{_total(m[0])}@{mark} ", text)
    text = " ".join(text.split())
    asked_for: list[re.Match[str]] = []
    only_about: list[re.Match[str]] = []
    for match in _NOUN.finditer(text):
        noun = match[1]
        before = re.sub(_EXTRA + "$", "", text[: match.start()])
        after = text[match.end():]
        in_list = re.search(r"(?:,|\band) $", before) or re.match(
            r"(?:,? and|,) " + _EXTRA + r"(?:@|orders\b|units\b|customers\b)", after)
        if re.search(rf"\b{_NUMBER} $", before):
            continue  # "orders with two units"
        if noun == "customers" and not in_list and (_BUYS.search(after) or _ONE_OF.search(before)):
            continue  # "what did customers buy", "the biggest customers"
        # "Products by orders" and "sales in units" do ask for that measure.
        asked = in_list or (noun != "customers" and before.endswith("by ")) or (
            noun == "units" and before.endswith("in "))
        if _ABOUT.search(before) and not asked:
            only_about.append(match)
        else:
            asked_for.append(match)
    if not asked_for and "@" not in text:
        asked_for = only_about  # "figures for orders in Q4"
    for match in reversed(asked_for):
        text = f"{text[: match.start()]}@{match[0]}{text[match.end():]}"
    return text


def _total(phrase: str) -> str:
    """Keep a first word that can mark an overall figure."""
    return word[0] if (word := re.match("(?:total|overall) ", phrase)) else ""
