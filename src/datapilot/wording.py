"""Checks what the local model writes before a person sees it.

The model has seen no results, so nothing that it writes may sound like one: "There were 90 orders",
"You sold twelve units", "Sales doubled". A number is accepted only if it clearly is a date, the size of
a ranking, a limit that the user wrote, or a count of periods or choices. Anything else is left out, also
when the user wrote the same number for something else.

This is a list of patterns and not a test of truth: a claim in words that no pattern knows can pass. The
figures of an answer never come from this text, and the page marks it as the model's own words.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

NOT_SHOWN = "the model has not seen any results, so it may not state any"

_SMALL = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_VALUES = {**{word: i for i, word in enumerate(_SMALL)}, **{word: 10 * i for i, word in enumerate(_TENS, 2)}}
_ONES = "|".join(_SMALL[1:10])
_WORD = rf"(?:(?:{'|'.join(_TENS)})(?:[- ](?:{_ONES}))?|{'|'.join(_SMALL)})"
_LARGE = r"(?:hundreds?|thousands?|millions?|billions?|dozens?)"
_NUMBER = re.compile(rf"\d[\d.,]*(?<![.,])(?: ?{_LARGE}\b)?|\b{_WORD}(?:[- ](?:and[- ])?(?:{_WORD}|{_LARGE}))*\b|\b{_LARGE}\b")

_COUNTED = r"(?:orders?|customers?|units?|items?|buyers?|people|sales|purchases?|transactions?|clients?|shoppers?)"
_TIME = r"(?:days?|weeks?|months?|quarters?|years?|periods?|dates?)"
_CHOICE = r"(?:options?|choices?|details?|things?|kinds?|ways?|questions?|figures?|measures?|messages?|steps?|parts?)"
_GROUP = r"(?:products?|regions?|categor(?:y|ies)|customers?|groups?|months?|quarters?)"
_MOST = r"(?:most|fewest|highest|lowest|best|worst|least|largest|smallest|biggest|top|bottom|leading)"
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_YEAR = r"(?:19|20)\d\d(?!\d|[.,]\d)"
_DAY = r"(?:3[01]|[12]\d|0?[1-9])(?:st|nd|rd|th)?(?![\d%]|[.,]\d)"
_TO = r"(?: ?(?:-|to|until|through|and|or) ?)"
_STATES = r"(?:is|are|was|were|be|been|had|has|have|sold|made|got|reached|hit|totall?ed|saw|see|shows?|counted|found)"
_MONEY_BEFORE = re.compile(r"(?:\$|\b(?:usd|eur|gbp)) ?$")
_MONEY_AFTER = re.compile(r"^ ?(?:[$%]|(?:percent|dollars?|euros?|pounds?|cents|usd|eur|gbp)\b)")
_LINKS = r"(?:for|and|or|of|in|with|by|to|the|from|is|are|was|were)"
_COUNT_AFTER = re.compile(rf"^ (?:(?!{_LINKS}\b)\w+ )?{_COUNTED}\b")
_DATES = re.compile("|".join((  # forms that only dates have
    rf"\b{_YEAR}-\d\d-\d\d\b", rf"\b{_YEAR}-(?:q[1-4]|\d\d)\b", rf"\b(?:q|quarter )[1-4]\b",
    rf"\b{_MONTH} {_DAY}(?:{_TO}{_DAY})?\b", rf"\b{_DAY}(?:{_TO}{_DAY})? (?:of )?{_MONTH}\b(?! be\b)", r"\b\d{1,2}(?:st|nd|rd|th)\b")))
# One or more numbers such as 2025. They are dates only if the words around them say so; see _is_date.
_YEARS = re.compile(rf"(?<!\d)(?<!\d[.,]){_YEAR}(?:(?:,? (?:and|or|to|until|through) |, | ?- ?){_YEAR})*")
_TIME_LABEL = re.compile(rf"\b(?:{_TIME}|calendar|when)\b")
_COUNT_LABEL = re.compile(rf"\b(?:{_COUNTED}|revenues?|turnover|income|total|totals|counts?|numbers?|amounts?|figures?|results?|answer|value|sum)\b")
_DATE_BEFORE = re.compile(  # words directly before a year
    rf"(?:~,?|\b{_MONTH}|\b(?:in|for|during|since|until|till|through|before|after|from|between|choose|pick|select|use|covers?|covering|covered|mean|meant|say|said|"
    rf"about|early|mid|late|(?:the|calendar|full|whole|entire) years?|(?:all|end|start|beginning|half|quarters?|months?|rest|part|"
    rf"spring|summer|autumn|winter) of|(?:products?|regions?|categor(?:y|ies)) of)) $")
_DATE_AFTER = re.compile(rf"^ (?:(?:is|are|was|as) [^.?!]*\b{_TIME}\b|(?:is|are) (?:[^.?!]* )?(?:available|recorded|covered)\b)")
_HAD = re.compile(rf"\b(?:there|we|you|they|shop|business) (?:\w+ )?{_STATES} $")
_COPULA = re.compile(rf"\b{_STATES}(?: (?:about|around|exactly|only|just|over|nearly|almost|a total of|at|between))? $")

_SIZE = rf"(?:\d+|{_WORD})"
_RANKING = re.compile(rf"\b{_MOST} (?P<a>{_SIZE})\b(?: (?:or|and|to) (?P<b>{_SIZE})\b)?|\b(?P<c>{_SIZE}) (?:{_GROUP} )?{_MOST}\b"
                      rf"|\b(?P<d>{_SIZE}) {_GROUP} (?:with|by|that|which)\b[^.?!]*\b{_MOST}\b")
_LIMIT_BEFORE = re.compile(r"\b(?:over|above|more than|greater than|higher than|larger than|at least|minimum(?: of)?|under|below|"
                           r"less than|lower than|fewer than|smaller than|bigger than|at most|maximum(?: of)?|up to|exceed(?:s|ing)?|"
                           r"between|between \S+ and) (?:[$] ?|(?:usd|eur|gbp) )?$")
_LIMIT_AFTER = re.compile(r"^ ?(?:[$%]|percent|dollars?|euros?|pounds?|cents|usd|eur|gbp|units|items|orders)? ?(?:or|and) (?:more|less|fewer|higher|lower|above|over|below)\b")

_OPENER = re.compile(
    r"^(?:(?:and|or|so|but|then|also|sorry|please|ok|okay|thanks|hello|hi)\b ?)*"
    r"(?:which|what|whose|who|when|where|how|do|does|did|would|should|shall|could|can|may|will|is|are|"
    r"(?:for|in|by|from|over|of|to) (?:which|what))\b", re.I)
_TELLS = re.compile(r"\b(?:did|do) (?:you|we) (?:know|realise|realize|notice|see)\b|\b(?:are|were) you aware\b", re.I)
_MISSING = re.compile(r"\b(?:(?:is|are|was|were|has|have|had|do|does|did|can|could|will) ?(?:not|never|n't)|cannot)\b"
                      r"(?: (?:been|yet|currently|be))*(?: (?:recorded|clear|stated|included|available|given|specified|mentioned|"
                      r"said|known|sure|covered|stored|certain|record|say|have))?", re.I)
_SUBJECT = (r"(?:orders?|customers?|units?|items?|sales|revenues?|turnover|income|products?|regions?|categor(?:y|ies)|"
            r"shop|business|total|figures?|results?|we|you|they|it|one|none|buyers?|people)")
_ROSE = (r"(?:rose|risen|fell|fallen|grew|grown|increased|decreased|dropped|declined|doubled|tripled|halved|gained|lost|"
         r"totall?ed|reached|exceeded|amounted|peaked|led|beat|outperformed|performed|jumped|improved|climbed|"
         r"did (?:much |far )?(?:better|worse|well|badly|poorly)|came (?:to|from|in)|went (?:up|down|to)|made up|accounted)")
_SOLD = r"(?:sold|made|earned|bought|spent|placed|ordered|generated|brought|received|got|took)"
_BETTER = (r"(?:highest|lowest|most|fewest|best|worst|higher|lower|more|fewer|less|least|larger|largest|smaller|biggest|strong|"
           r"weak|good|bad|great|up|down|flat|rising|falling|growing|shrinking|leading|ahead|behind)")


def stated_result(text: str, said: Iterable[str], names: Iterable[str] = (), message: bool = True) -> str:
    """The part of a model's text that reads like a result, or "".

    ``said`` is what the user wrote, and ``names`` the regions, products and categories. With
    ``message`` false, the text only repeats a request, such as "the product that sold the most".
    """
    said = [_simple(words) for words in said]
    asked = [_without_dates(words) for words in said]
    sizes = {value for words in asked for match in _NUMBER.finditer(words) if (value := _value(match[0])) is not None}
    limits = {value for words in asked for match in _NUMBER.finditer(words)
              if _is_limit(words, match) and (value := _value(match[0])) is not None}
    years = frozenset(year for words in said for year in re.findall(_YEAR, words) if float(year) not in limits)
    named = "|".join(re.escape(name.lower()) for name in names) or "x^"
    subject = rf"(?:{_SUBJECT}|{named})"
    for sentence in re.split(r"(?<=[.!?])(?!\d)\s*|[\n;]+", _simple(text)):
        sentence = _without_dates(sentence, years)
        for clause in re.split(r"[,:]\s|\s[-–—]\s|\b(?:but|while|because|although|since|whereas)\b", sentence):
            clause = clause.strip()
            question = bool(_OPENER.match(clause)) and not _TELLS.search(clause)
            if found := _number(clause, sizes, limits, question or not message, subject):
                return found
            if (not question or not message) and (found := _claim(clause, subject, named, message)):
                return found
    return ""


def _simple(text: str) -> str:
    """Lower case, ordinary digits, no hidden characters, and a space between "were" and "90"."""
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    text = "".join("$" if unicodedata.category(c) == "Sc" else c for c in text)  # every currency
    text = " ".join(text.replace("’", "'").replace("–", "-").replace("—", " - ").replace("\n", " ; ").split()).lower()
    text = re.sub(r"(?<=[a-z])(?=\d)(?<!\bq)|(?<=\d)(?=[a-z])(?!(?:st|nd|rd|th)\b)", " ", text)
    return re.sub(r"(?<=[:,;])(?=[a-z\d])(?<!\d[:,;])", " ", " ".join(text.split()))


def _value(words: str) -> float | None:
    words = words.strip(" .,")
    if re.fullmatch(r"\d[\d,]*(?:\.\d+)?", words):
        return float(words.replace(",", ""))
    parts = [part for part in re.split(r"[- ]", words) if part != "and"]
    if len(parts) <= 2 and all(part in _VALUES for part in parts):
        return float(sum(_VALUES[part] for part in parts))
    return None


def _without_dates(sentence: str, known: frozenset[str] = frozenset()) -> str:
    """Put "~" in place of every date. Money and counts stay, also if they look like a year.

    ``known`` are years that the user named, so "the 2024 orders" can mean the orders of that year.
    """
    def cut(match: re.Match[str]) -> str:
        text, after = match.string, match.string[match.end():]
        counted = _COUNT_AFTER.match(after) and not re.search(r"\d-|q|quarter|[a-z]$", match[0])
        money = _MONEY_BEFORE.search(text[:match.start()]) or _MONEY_AFTER.match(after)
        return match[0] if money or counted or _HAD.search(text[:match.start()]) else "~"

    sentence = _DATES.sub(cut, sentence)
    return _YEARS.sub(lambda match: "~" if _is_date(sentence[:match.start()], match[0], sentence[match.end():], known)
                      else match[0], sentence)


def _is_date(before: str, years: str, after: str, known: frozenset[str]) -> bool:
    """Whether numbers such as "2024 or 2025" are years here. Without a sign of time they are not."""
    if _MONEY_BEFORE.search(before) or _MONEY_AFTER.match(after) or _COPULA.search(before) and _COUNT_LABEL.search(before):
        return False
    if _HAD.search(before):
        return False
    clause = re.split(r"[,;:(.!?]\s*", before.rstrip(" ,;:("))[-1]
    question = any(_OPENER.match(part) and not _TELLS.search(part) for part in (before + years, clause.strip()))
    several = len(re.findall(_YEAR, years)) > 1
    counts = [match.end() for match in _COUNT_LABEL.finditer(before)]
    times = [match.end() for match in _TIME_LABEL.finditer(before)]
    if _COUNT_AFTER.match(after) and (not question or before.endswith("(") or re.search(r"\b(?:of|that|with)\b", before)):
        return question and bool(_DATE_BEFORE.search(before)) or before.endswith(" the ") and years in known
    if _DATE_BEFORE.search(before):
        return True
    if re.search(r"(?:[:=(]| -) ?$", before):  # a label, as in "Orders: 2025"
        return bool(times) and (not counts or question and (several or times[-1] > counts[-1]))
    if re.match(r" (?:cannot|can't|is not|isn't)\b", after):
        return True
    if re.match(r"^\W*(?:is|are|was|were)\b", before) and counts:  # "Is the number of orders 2025?"
        return bool(times) and times[-1] > counts[-1]
    if question:
        return True
    if times:
        return not counts
    return not before.strip() and bool(_DATE_AFTER.match(after) or several and after.startswith("?")) and not _COUNT_LABEL.search(after)


def _is_limit(text: str, match: re.Match[str]) -> bool:
    return bool(_LIMIT_BEFORE.search(text[:match.start()]) or _LIMIT_AFTER.match(text[match.end():]))


def _number(clause: str, sizes: set[float], limits: set[float], question: bool, subject: str) -> str:
    """A number that is no date, ranking size, limit of the user, or count of periods or choices."""
    ranked = {match.start(group) for match in _RANKING.finditer(clause) for group in "abcd" if match[group]}
    states = re.search(rf"\b(?:there|{subject}) (?:only |just |already )?{_STATES}\b|\b(?:there's|you've|we've)\b", clause)
    for match in _NUMBER.finditer(clause):
        value, before, after = _value(match[0]), clause[:match.start()], clause[match.end():]
        counted = re.match(rf" ?(?:\w+ )?{_COUNTED}\b", after)
        if value in limits and (question or not states) and _is_limit(clause, match):
            continue
        if _MONEY_BEFORE.search(before) or _MONEY_AFTER.match(after):
            return match[0]
        if match.start() in ranked and (question or value in sizes and not states):
            continue
        if re.match(rf" (?:\w+ )?(?:{_TIME}|{_CHOICE})\b", after) and not re.search(rf"\b(?:{_SOLD}|{_ROSE})\b", clause):
            continue
        if question and re.search(r"\b(?:which|what)(?: of the)? $", before) and (value == 2 or value in sizes):
            continue
        if value == 1 and not counted and not re.search(rf"\b{_STATES} (?:only |just )?$", before):
            continue  # "which one"
        if value == 2 and not counted and not states and re.search(r"\b(?:the|these|those|of) $", before):
            continue
        return match[0]
    return ""


def _claim(clause: str, subject: str, named: str, message: bool) -> str:
    """A statement about results in words, such as "sales doubled" or "the West was the best region"."""
    clause = re.sub(r"\b(?:whether|if)\b.*", " ", _MISSING.sub(" ", clause))  # what is not known is not claimed
    patterns = [rf"\b(?:there|you|we) (?:was|were|is|are|had|have|has)(?: been)? (?:no|few|many|several|a lot of) (?:\w+ )?{_COUNTED}\b",
                rf"^none of\b.*\b{_STATES}\b"]
    if message:
        patterns += [
            rf"\b{subject}\b.*\b(?:was|were|had|{_ROSE})\b",
            rf"\b(?:we|you|they|it|shop|business|buyers?|people|nobody|no one|customers?|{named}) (?:\w+ly )?{_SOLD}\b",
            rf"~ (?:was|were|had|{_ROSE})\b", rf"~ (?:is|has)\b.*\b{_BETTER}\b",
            rf"\b{subject}\b.*\b(?:is|are|has|have|shows?|looks?)\b.*\b{_BETTER}\b",
            rf"\b{_BETTER}\b.*\b(?:was|were|is|are) (?:the |in )?(?:{subject}|{_MONTH})\b",
        ]
    return next((match[0] for pattern in patterns if (match := re.search(pattern, clause))), "")
