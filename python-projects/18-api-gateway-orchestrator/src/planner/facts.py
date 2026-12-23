"""Pulling plain facts out of a question: cities, dates, nights, budgets, currencies.

Pure functions with no model involved. The rule-based planner is built on them, and the model
planner uses them for the things a function call cannot express (a total budget, a wish to see
prices in dollars). Every guess that fills a gap is reported as a note, never hidden.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

MONTHS = {"jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
          "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
          "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12}
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
CURRENCIES = {"eur": "EUR", "euro": "EUR", "euros": "EUR", "€": "EUR",
              "usd": "USD", "dollar": "USD", "dollars": "USD", "$": "USD",
              "gbp": "GBP", "pound": "GBP", "pounds": "GBP", "£": "GBP",
              "chf": "CHF", "franc": "CHF", "francs": "CHF", "swiss franc": "CHF", "swiss francs": "CHF",
              "sterling": "GBP", "quid": "GBP",
              "jpy": "JPY", "yen": "JPY", "inr": "INR", "rupee": "INR", "rupees": "INR"}
_CUR = r"(?:(?:euros?|eur|usd|dollars?|gbp|pounds?|sterling|quid|chf|swiss\s+francs?|francs?|jpy|yen|inr|rupees?)(?![a-z])|€|\$|£)"   # whole words, longest first
_MON = "(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + ")"
_NUM = r"\d[\d,]*(?:\.\d+)?"
# "last Tuesday", "last week", "this past Sunday", "3 days ago". Not "the last week" or "last Friday of January": those can be ahead.
_PAST = re.compile(
    r"(?<!\bthe )\b(?:last|previous|this past)\s+(?:" + "|".join(WEEKDAYS) + "|" + "|".join(m for m in MONTHS if len(m) > 3 or m == "may")
    + r"|week|weekend|month|year)\b(?!\s+(?:of|in)\s+(?:(?:the|this|next)\s+)?(?:" + _MON + r"|month|year)\b)"
    r"|\b(?:\d+|a|an|one|two|three|a few|a couple of)\s+(?:days?|weeks?|months?|years?)\s+ago\b")


def number(text: str) -> float:
    return float(text.replace(",", ""))


def currency_code(word: str) -> str | None:
    return CURRENCIES.get(re.sub(r"\s+", " ", word.strip().lower()))


# ---- cities -------------------------------------------------------------------------------

def find_cities(text: str, cities: list[str]) -> list[tuple[str, int]]:
    """Known cities in the text, in order, as (name, position). Matching ignores case."""
    found = []
    for c in cities:
        for m in re.finditer(r"\b" + re.escape(c.lower()) + r"\b", text.lower()):
            found.append((c, m.start()))
    return sorted(found, key=lambda x: x[1])


_NOT_PLACES = set(MONTHS) | set(WEEKDAYS) | {"the", "a", "an", "my", "our", "your", "this", "next", "last", "tomorrow",
                                              "today", "tonight", "euros", "euro", "dollars", "dollar", "pounds",
                                              "pound", "yen", "i", "it", "we", "you", "me", "us", "them", "there",
                                              "here", "that", "these", "those", "one", "two", "three", "four", "swiss"}


def unknown_places(text: str, cities: list[str]) -> list[str]:
    """Capitalised words after in/to/from/visit that are not a known city (so we can say we do not know them)."""
    known = {c.lower() for c in cities}
    out = []
    for m in re.finditer(r"\b(?:in|to|from|visit|visiting|near|around)\s+([A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)?)", text):
        word = m.group(1)
        first = word.split()[0].lower()
        if word.lower() in known or first in _NOT_PLACES or first in known or first in CURRENCIES:       # "in INR" is a currency, not a place
            continue
        out.append(word)
    return out


@dataclass
class Route:
    origin: str | None = None
    destination: str | None = None
    others: list[str] = field(default_factory=list)   # other cities mentioned (for weather/hotels/events in each)


def find_route(text: str, cities: list[str]) -> Route:
    low = text.lower()
    c = r"(" + "|".join(re.escape(x.lower()) for x in cities) + r")"
    canon = {x.lower(): x for x in cities}
    for pattern, order in ((rf"\bfrom\s+{c}\s+to\s+{c}\b", "od"), (rf"\b{c}\s+to\s+{c}\b", "od"),
                           (rf"\bto\s+{c}\s+from\s+{c}\b", "do"), (rf"\b{c}\s*(?:-|–|→|->)\s*{c}\b", "od")):
        m = re.search(pattern, low)
        if m:
            a, b = canon[m.group(1)], canon[m.group(2)]
            o, d = (a, b) if order == "od" else (b, a)
            return Route(o, d, [d])
    mentioned = [n for n, _ in find_cities(text, cities)]
    m = re.search(rf"\bfrom\s+{c}\b", low)
    origin = canon[m.group(1)] if m else None
    rest = [x for x in dict.fromkeys(mentioned) if x != origin]
    return Route(origin, rest[0] if rest else None, rest)


# ---- dates --------------------------------------------------------------------------------

@dataclass
class Dates:
    first: date | None = None
    last: date | None = None
    weekend: bool = False
    past: bool = False
    said: str = ""                      # the words that put it in the past, when no date can be read from them
    exact: bool = False                 # worked out from a phrase like "the last Friday of January"
    notes: list[str] = field(default_factory=list)

    @property
    def span_days(self) -> int:
        return 1 if not (self.first and self.last) else (self.last - self.first).days + 1


# "Did it rain?" and "has it snowed?" ask about what happened, and only forecasts are on offer.
_HAPPENED = re.compile(r"\b(?:did|has|had|was)\s+it\s+(?:been\s+)?(?:rain|rained|raining|snow|snowed|snowing)\b")


def _year(day: int, month: int, year: str | None, today: date) -> date | None:
    """The date asked for. With no year, the first one that exists on or after today (so 29 February finds the next leap year)."""
    if year:
        try:
            return date(int(year), month, day)
        except ValueError:
            return None
    for y in range(today.year, today.year + 9):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if d >= today:
            return d
    return None


def upcoming_weekday(today: date, weekday: int, *, include_today: bool = False) -> date:
    ahead = (weekday - today.weekday()) % 7
    if ahead == 0 and not include_today:
        ahead = 7
    return today + timedelta(days=ahead)


_ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "last": -1, "final": -1}
_OF_MONTH = re.compile(r"\b(" + "|".join(_ORDINALS) + r")\s+(" + "|".join(WEEKDAYS) + r"|weekend|week|day)\s+(?:of|in)\s+"
                       r"(?:(" + _MON + r")\b(?:,?\s+(\d{4}))?|(this|next|the)\s+month\b)")
# A month with no day in it. "may" and "march" are also ordinary words, so they need "in", "mid" and the like before them.
_VAGUE = re.compile(r"\b(january|february|april|june|july|august|september|october|november|december|(?:this|next)\s+month)\b"
                    r"|\b(?:in|of|early|late|mid|during)[\s-]+(may|march)\b")


def _in_month(which: int, what: str, year: int, month: int) -> tuple[date, date]:
    """(first, last) day meant by e.g. the last Friday (or weekend, week, day) of a month."""
    days = [date(year, month, 1) + timedelta(days=i) for i in range(31)]
    days = [d for d in days if d.month == month]
    if what in WEEKDAYS:
        d = [d for d in days if d.weekday() == WEEKDAYS[what]][which]
        return d, d
    if what == "day":
        return days[which], days[which]
    if what == "weekend":               # Friday to Sunday, with the Saturday and Sunday both inside the month
        sat = [d for d in days if d.weekday() == 5 and (d + timedelta(days=1)).month == month][which]
        return sat - timedelta(days=1), sat + timedelta(days=1)
    start = days[-7] if which == -1 else days[7 * which]
    return start, start + timedelta(days=6)


def _month_phrase(m: re.Match, today: date) -> Dates:
    which, what = _ORDINALS[m.group(1)], m.group(2)
    if m.group(5):                      # this month, next month
        month = today.month % 12 + 1 if m.group(5) == "next" else today.month
        year = today.year + (m.group(5) == "next" and today.month == 12)
        first, last = _in_month(which, what, year, month)
    else:
        month = MONTHS[m.group(3)]
        year = int(m.group(4)) if m.group(4) else today.year
        first, last = _in_month(which, what, year, month)
        if not m.group(4) and last < today:
            first, last = _in_month(which, what, year + 1, month)
    if last < today:
        return Dates(first=first, last=last, past=True)
    first = max(first, today)
    meant = first.isoformat() + (f" to {last.isoformat()}" if last > first else "")
    return Dates(first=first, last=last, weekend=what == "weekend", exact=True, notes=[f"'{m.group(0)}' taken as {meant}"])


def vague_month(text: str) -> str | None:
    """The month named without a day, if any: guessing a day for it would answer a different question."""
    m = _VAGUE.search(text.lower())
    return (m.group(1) or m.group(2)) if m else None


def parse_dates(text: str, today: date) -> Dates:
    low = text.lower()
    if m := _PAST.search(low):
        rest = parse_dates(_PAST.sub(" ", low), today)
        if rest.first:                  # "I missed it last week, what is on tomorrow?" is about tomorrow
            return rest
        return Dates(past=True, said=m.group(0))
    out = Dates()
    found: list[date] = []

    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", low):
        try:
            found.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            pass
    spans = []
    for m in re.finditer(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:-|–|to|until|till)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MON})\b(?:,?\s+(\d{{4}}))?", low):
        a = _year(int(m.group(1)), MONTHS[m.group(3)], m.group(4), today)
        b = _year(int(m.group(2)), MONTHS[m.group(3)], m.group(4), today)
        if a and b:
            found += [a, b]
            spans.append(m.span())
    for m in re.finditer(rf"\b({_MON})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:-|–|to|until|till)\s*(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", low):
        a = _year(int(m.group(2)), MONTHS[m.group(1)], m.group(4), today)
        b = _year(int(m.group(3)), MONTHS[m.group(1)], m.group(4), today)
        if a and b:
            found += [a, b]
            spans.append(m.span())
    for m in re.finditer(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MON})\b(?:,?\s+(\d{{4}}))?", low):
        d = _year(int(m.group(1)), MONTHS[m.group(2)], m.group(3), today)
        if d:
            found.append(d)
    for m in re.finditer(rf"\b({_MON})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!\s*(?:-|–|to)\s*\d)(?:,?\s+(\d{{4}}))?", low):
        if any(s[0] <= m.start() < s[1] for s in spans):
            continue
        d = _year(int(m.group(2)), MONTHS[m.group(1)], m.group(3), today)
        if d:
            found.append(d)
    if found:
        found = sorted(found)
        out.first, out.last = found[0], found[-1]
        out.past = out.first < today
        return out

    if m := _OF_MONTH.search(low):
        return _month_phrase(m, today)

    if re.search(r"\b(?:yesterday|last night)\b", low):
        out.first = out.last = today - timedelta(days=1)
        out.past = True
    elif re.search(r"\bday after tomorrow\b", low):
        out.first = out.last = today + timedelta(days=2)
    elif re.search(r"\btomorrow\b", low):
        out.first = out.last = today + timedelta(days=1)
    elif re.search(r"\b(?:today|tonight)\b", low):
        out.first = out.last = today
    elif m := re.search(r"\bin\s+(\d{1,2})\s+(day|days|week|weeks)\b", low):
        n = int(m.group(1)) * (7 if m.group(2).startswith("week") else 1)
        out.first = out.last = today + timedelta(days=n)
    elif re.search(r"\bnext\s+weekend\b", low):
        sat = upcoming_weekday(today, 5, include_today=True) + timedelta(days=7)
        out.first, out.last, out.weekend = sat - timedelta(days=1), sat + timedelta(days=1), True
        out.notes.append(f"'next weekend' taken as {out.first.isoformat()} to {out.last.isoformat()}")
    elif re.search(r"\b(?:this\s+|the\s+|a\s+)?weekend\b", low) and today.weekday() == 6:
        out.first = out.last = today                      # asked on a Sunday: what is left of the weekend is today
        out.weekend = True
    elif re.search(r"\b(?:this\s+|the\s+|a\s+)?weekend\b", low):
        sat = upcoming_weekday(today, 5, include_today=True)
        out.first, out.last, out.weekend = sat - timedelta(days=1), sat + timedelta(days=1), True
        if sat - timedelta(days=1) < today:
            out.first = today
    elif m := re.search(rf"\b(next\s+|this\s+|on\s+)?({'|'.join(WEEKDAYS)})\b", low):
        d = upcoming_weekday(today, WEEKDAYS[m.group(2)])
        if (m.group(1) or "").strip() == "next":
            d += timedelta(days=7)
        out.first = out.last = d
    if out.first is None and (m := _HAPPENED.search(low)):
        return Dates(past=True, said=m.group(0))
    return out


def parse_nights(text: str, dates: Dates) -> tuple[int | None, str]:
    """(nights, note). Nights stated outright win; then a weekend or a date range; else None."""
    low = text.lower()
    if m := re.search(r"\b(\d{1,2})\s*[- ]?nights?\b", low):
        return int(m.group(1)), ""
    for m in re.finditer(r"\b(?:a|one)\s+night\b|\bovernight\b", low):
        if not re.search(r"(?:\d|€|\$|£|eur|euros?|per)\s*$", low[: m.start()]):     # "120 a night" is a price, not a stay
            return 1, ""
    if m := re.search(r"\b(\d{1,2})\s*[- ]?days?\b(?!\s+(?:from|ago))", low):
        n = max(1, int(m.group(1)) - 1)
        return n, f"'{m.group(1)} days' taken as {n} nights"
    if re.search(r"\b(?:a|one|1)\s*[- ]?week\b|\bweek-?long\b", low):
        return 7, ""
    if dates.weekend:
        return 2, ""
    if dates.first and dates.last and dates.last > dates.first:
        return (dates.last - dates.first).days, ""
    return None, ""


def past_message(dates: Dates) -> str:
    if _HAPPENED.fullmatch(dates.said):
        return "I can only look ahead: I have no record of past weather. Ask me about today or a later day."
    when = dates.first.isoformat() if dates.first else f"'{dates.said}'"
    return f"{when} has already passed. Ask me about today or a later day."


# ---- money ----------------------------------------------------------------------------------

@dataclass
class Budget:
    amount: float
    currency: str
    per_night: bool
    assumed_currency: bool = False


def parse_budget(text: str) -> Budget | None:
    low = text.lower()
    key = r"(?:under|below|less\s+than|max(?:imum)?(?:\s+of)?|up\s+to|at\s+most|within|no\s+more\s+than|budget(?:\s+of|\s+is)?|cheaper\s+than|not\s+(?:more|over)\s+than)"
    patterns = (
        (rf"\b{key}\s*({_CUR})?\s*({_NUM})\s*({_CUR})?", False),
        (rf"({_CUR})?\s*({_NUM})\s*({_CUR})?(?=\s*(?:per night|a night|/\s*night|each night|nightly|budget|total|max))", True),
    )
    for pattern, loose in patterns:
        for m in re.finditer(pattern, low):
            word = m.group(1) or m.group(3)
            tail = low[m.end(): m.end() + 14]
            per = bool(re.match(r"\s*(?:per night|a night|/\s*night|each night|nightly)", tail))
            if not word and (re.match(r"\s*(?:nights?|days?|km|degrees?|c\b|%)", tail) or (loose and not per)):
                continue                       # a bare number is only a price when it is "per night"
            return Budget(number(m.group(2)), currency_code(word) if word else "EUR", per, assumed_currency=not word)
    return None


def parse_conversion(text: str) -> tuple[float | None, str, str] | None:
    """'convert 100 euros to dollars' / 'how much is 50 pounds in yen' / '$100 to euros' -> (amount, from, to)."""
    low = text.lower()
    for pattern, src_group in ((rf"({_NUM})\s*({_CUR})\s+(?:to|in|into|as)\s+({_CUR})", 2),
                               (rf"({_CUR})\s*({_NUM})\s+(?:to|in|into|as)\s+({_CUR})", 1)):
        for m in re.finditer(pattern, low):
            amount = m.group(1) if src_group == 2 else m.group(2)
            src, dst = currency_code(m.group(src_group)), currency_code(m.group(3))
            if src and dst and src != dst:
                return number(amount), src, dst
    # the other way round: "how many francs is 200 pounds?" (the answer's currency comes first)
    for m in re.finditer(rf"\bhow\s+(?:many|much)\s+({_CUR})\s+(?:is|are|in|for)\s+({_CUR})?\s*({_NUM})\s*({_CUR})?", low):
        dst, src = currency_code(m.group(1)), currency_code(m.group(2) or m.group(4) or "")
        if src and dst and src != dst:
            return number(m.group(3)), src, dst
    return None


def parse_display_currency(text: str) -> str | None:
    m = re.search(rf"\b(?:in|show\s+(?:me\s+)?(?:the\s+)?(?:prices\s+)?in|display\s+in)\s+({_CUR})", text.lower())
    return currency_code(m.group(1)) if m else None


def mentions_exchange_rates(text: str) -> bool:
    low = text.lower()
    return bool(re.search(r"\b(?:exchange\s+rates?|currency\s+rates?)\b", low)
                or re.search(rf"\brates?\s+(?:for|of|against)\s+(?:the\s+)?{_CUR}", low))
