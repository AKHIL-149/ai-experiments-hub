"""The keyword parser: the plain baseline the model has to beat. Word lists and regular expressions, tuned on the development
questions only. It is also what `ask` falls back to when no model is running."""
import re
from datetime import date, timedelta

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"], 1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}

UNSUPPORTED = [
    (r"\b(say|said|says|wrote|write|written|content|body|text of|read in)\b", "the text of emails and notes is never read"),
    (r"\b(who|whom|colleague|boss|person|people|friend)\b", "people's names and addresses are not kept"),
    (r"\btitle\b|\bsubject\b|\bcalled\b", "titles are not used for answers"),
    (r"\b(will|tomorrow|next week|next month|predict|forecast)\b", "forecasts are not built yet"),
    (r"\b(steps|walk|sleep|heart|song|music|listen|spend on|spent on|money|groceries|bought|buy)\b", "that is not in any source"),
    (r"\b(get|got|receive|received|inbox)\b.*\b(email|emails|mail)\b", "received mail is kept but not counted as anything you did"),
]
INSIGHTS = r"\b(unusual|anomal\w*|odd|strange|pattern\w*|trend\w*|change\w*|changed|shift\w*|stand out|stood out|insight\w*|notice\w*)\b"


def _measure(q: str) -> str | None:
    how_many = bool(re.search(r"\bhow many\b|\bnumber of\b|\bcount\b", q))
    rules = [
        (r"\brepl\w*|\banswer\w* (an |my |)e?-?mail", "reply_min"),
        (r"\bnotes?\b.*\b(length|long|words?)\b|\b(length|long|words?)\b.*\bnotes?\b", "note_words"),
        (r"\bnotes?\b|\bjournal\b", "notes"),
        (r"\bfocus blocks?\b", "focus_blocks" if how_many else "focus_min"),
        (r"\bfocus\w*", "focus_min"),
        (r"\bcommit\w*", "commits"),
        (r"\bmeetings?\b|\bcalendar\b", "meetings" if how_many else "meeting_min"),
        (r"\b(send|sent|sending)\b", "sent"),
        (r"\bhow long\b.*\bsessions?\b", "active_min"),
        (r"\bsessions?\b", "sessions"),
        (r"\bleisure\b|\bfun\b", "leisure_min"),
        (r"\b(e-?mail|mail|chat|comms)\b", "comms_min"),
        (r"\b(start|begin|first|earliest)\b", "first_hour"),
        (r"\b(finish|stop|end|latest|evening|last activity|late)\b", "last_hour"),
        (r"\b(site|sites|website|websites|pages?|visit\w*|brows\w*|web)\b", "visits"),
        (r"\b(work|working|worked|productive)\b", "work_min"),
        (r"\b(active|busy|busiest|quiet|quietest|time)\b", "active_min"),
    ]
    for pattern, name in rules:
        if re.search(pattern, q):
            return name
    return None


def _month(word: str, today: date) -> str:
    m = MONTHS[word]
    y = today.year if m <= today.month else today.year - 1
    return f"{y:04d}-{m:02d}"


def _day(text: str, today: date) -> date | None:
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if iso:
        return date(*map(int, iso.groups()))
    names = "|".join(MONTHS)
    m = re.search(rf"\b({names})\w* (\d{{1,2}})(?:st|nd|rd|th)?\b", text) or re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? ({names})\w*\b", text)
    if not m:
        return None
    a, b = m.groups()
    month, day = (a, b) if a in MONTHS else (b, a)
    y = int(_month(month, today)[:4])
    return date(y, MONTHS[month], int(day))


def _period(q: str, today: date) -> tuple[dict | None, dict | None]:
    """The period and, for comparisons, the second one."""
    names = "|".join(sorted(MONTHS, key=len, reverse=True))
    between = re.search(rf"between (\d{{1,2}}) and (\d{{1,2}}) ({names})", q)
    if between:
        a, b, m = between.groups()
        ym = _month(m, today)
        return {"type": "range", "start": f"{ym}-{int(a):02d}", "end": f"{ym}-{int(b):02d}"}, None
    months = [w for w in re.findall(rf"\b({names})\b", q) if not re.search(rf"\b{w} \d|\d+(st|nd|rd|th)? {w}\b", q)]
    rel = {"last week": {"type": "last_week"}, "this week": {"type": "this_week"}, "last month": {"type": "last_month"},
           "this month": {"type": "this_month"}}
    found = [(q.index(k), v) for k, v in rel.items() if k in q]
    found += [(q.index(w), {"type": "month", "month": _month(w, today)}) for w in months]
    if "yesterday" in q:
        found.append((q.index("yesterday"), {"type": "day", "day": str(today - timedelta(days=1))}))
    elif re.search(r"\btoday\b", q):
        found.append((q.index("today"), {"type": "day", "day": str(today)}))
    n = re.search(r"\b(?:last|past) (\d+|" + "|".join(NUMBERS) + r") (day|days|week|weeks)\b", q)
    if n:
        k = int(n.group(1)) if n.group(1).isdigit() else NUMBERS[n.group(1)]
        found.append((n.start(), {"type": "last_days", "n": k * (7 if n.group(2).startswith("week") else 1)}))
    d = _day(q, today)
    if d:
        found.append((0, {"type": "day", "day": str(d)}))
    found.sort(key=lambda x: x[0])
    if not found:
        return None, None
    return found[0][1], (found[1][1] if len(found) > 1 else None)


def parse(question: str, today: date) -> dict:
    q = " " + question.lower().strip().rstrip("?.! ") + " "
    q = re.sub(r"\s+", " ", q)
    for pattern, reason in UNSUPPORTED:
        if re.search(pattern, q):
            return {"kind": "unsupported", "reason": reason}
    measure = _measure(q)
    period, other = _period(q, today)
    if re.search(INSIGHTS, q):
        plan = {"kind": "insights"}
        kinds = []
        if re.search(r"unusual|anomal|odd|strange|stand out|stood out", q):
            kinds = ["day", "week"] if not re.search(r"\bdays?\b", q) else ["day"]
        if re.search(r"\btrend", q):
            kinds.append("trend")
        if re.search(r"change|shift", q):
            kinds.append("change")
        if kinds:
            plan["insight_kinds"] = kinds
        if measure and measure not in ("active_min",):
            plan["measure"] = measure
        if period:
            plan["period"] = period
        return plan
    if measure is None:
        return {"kind": "unsupported", "reason": "the question does not name anything that is measured"}
    plan = {"kind": "measure", "measure": measure}
    if re.search(r"\bmedian\b", q):
        plan["stat"] = "median"
    elif re.search(r"\b(average|on average|per day|a day|daily|usually|typical\w*|normally)\b", q):
        plan["stat"] = "average"
    if measure in ("first_hour", "last_hour", "reply_min", "note_words") and "stat" not in plan:
        plan["stat"] = "average"
    if re.search(r"\b(latest|longest|highest|most active day|maximum|max)\b", q) and measure in ("last_hour", "first_hour"):
        plan["stat"] = "max" if measure == "last_hour" or "latest" in q else "min"
    if re.search(r"\b(earliest|lowest|minimum)\b", q):
        plan["stat"] = "min"
    by = None
    if re.search(r"\b(per|by|each|every) month\b|\bwhich month\b|\bmonthly\b", q):
        by = "month"
    elif re.search(r"\b(per|by|each|every) week\b|\bwhich week\b|\bweeks\b|\bweekly\b|\bquietest week\b|\bbusiest week\b", q):
        by = "week"
    elif re.search(r"\b(which|what|by|per|each) weekday\b|\bweekday (has|is|do|am)\b|\bday of the week\b|\bwhich day of\b|\bmeeting day\b|\bwhen am i\b", q):
        by = "weekday"
    elif re.search(r"\b(time of day|during the day|which hours|what hours|hours do i|what time of)\b", q) and measure in ("commits", "visits", "sent"):
        by = "hour"
    elif re.search(r"\b(sites?|websites?)\b", q) and measure in ("visits", "work_min", "leisure_min", "comms_min", "other_min", "active_min"):
        by = "site"
    elif re.search(r"\b(which|what) day\b|\bon which day\b|\b(by|each) day\b|\bday ever\b", q):
        by = "day"
    if by:
        plan["by"] = by
        if re.search(r"\b(least|quietest|lowest|fewest)\b", q):
            plan["order"] = "least"
        elif re.search(r"\b(most|busiest|top|highest|productive)\b", q) or by in ("site",):
            plan["order"] = "most"
        top = re.search(r"\btop (\d+|" + "|".join(NUMBERS) + r")\b", q)
        if top:
            plan["limit"] = int(top.group(1)) if top.group(1).isdigit() else NUMBERS[top.group(1)]
        if by == "day" and plan.get("order"):
            plan["limit"] = 1
    if plan.get("stat") in ("max", "min") and by:
        plan.pop("stat")
    if period:
        plan["period"] = period
    if other and not by and re.search(r"\b(compare\w*|than|versus|vs|and)\b", q):
        plan["compare"] = other
    for d in DAYS:
        if re.search(rf"\b{d}s?\b", q):
            plan["days"] = d
    if re.search(r"\bweekends?\b", q):
        plan["days"] = "weekends"
    elif re.search(r"\bweekdays\b|\bon a weekday\b|\bworkdays?\b", q):
        plan["days"] = "weekdays"
    return plan
