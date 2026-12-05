"""Turning a question into a plan with the local model, or with the keyword rules.

The model sees the question, today's date, the span of the data and the vocabulary, and writes a plan as JSON in a fixed
shape. It sees no data. If the plan is refused by the checks, it is told why and gets one more try."""
import json
from dataclasses import dataclass
from datetime import date

from src.ask import rules
from src.ask.llm import LLMError
from src.ask.plan import INSIGHT_KINDS, MEASURES, WEEKDAYS, Plan, PlanError, plan_from_json

PERIOD_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["all", "last_days", "last_weeks", "this_week", "last_week", "this_month", "last_month",
                                            "month", "day", "range"]},
        "n": {"type": "integer"}, "month": {"type": "string"}, "day": {"type": "string"},
        "start": {"type": "string"}, "end": {"type": "string"},
    },
    "required": ["type"],
}
SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["measure", "insights", "unsupported"]},
        "measure": {"type": "string", "enum": list(MEASURES)},
        "stat": {"type": "string", "enum": ["total", "average", "median", "max", "min"]},
        "period": PERIOD_SCHEMA,
        "days": {"type": "string", "enum": ["all", "weekdays", "weekends", *WEEKDAYS]},
        "by": {"type": "string", "enum": ["none", "day", "weekday", "week", "month", "site", "hour"]},
        "order": {"type": "string", "enum": ["none", "most", "least"]},
        "limit": {"type": "integer"},
        "compare": PERIOD_SCHEMA,
        "insight_kinds": {"type": "array", "items": {"type": "string", "enum": list(INSIGHT_KINDS)}},
        "reason": {"type": "string"},
    },
    "required": ["kind"],
}

SYSTEM = """You turn a question about the user's own activity data into a JSON query plan. You never answer the question and
never compute anything: code runs the plan.

Today is {today} ({weekday}). The data covers {first} to {last}.

What is recorded: web page visits with their site (so visits and time per site can be counted), git commits, calendar
meetings with their times, notes edited with their word counts, emails sent with their times, and how long each sent
reply took after the mail it answers arrived (reply_min). From these, code works out time per day by kind of activity
(work, email and chat, leisure, other, meetings), sessions and focus blocks. Answer these with "measure".
Not recorded: the text of emails or notes, names or addresses of people, titles, emails received, health, music, money or
location data, and the future. Only a question that needs one of these gets {{"kind": "unsupported", "reason": "..."}}.

kind:
  "measure": a number from the data.
  "insights": patterns already found by statistical tests (trends, changes, weekday rhythms, unusual days and weeks).
     Use for questions like "anything unusual?", "what patterns...", "did something change?". insight_kinds narrows it:
     trend, change, weekday, hours (time of the week), week (unusual weeks), day (unusual days). measure narrows it too.
  "unsupported": cannot be answered from what is recorded; give a short reason.

measure (what to measure):
{measures}

stat: "total" (sum over the days), "average" (per day; per reply for reply_min; per note for note_words), "median",
  "max" (the highest day), "min" (the lowest day). Times of day (first_hour, last_hour) and reply_min / note_words cannot
  be "total". "usually", "typical", "per day", "on average" mean average.
period: {{"type": "all"}} (default), {{"type": "this_week"}}, {{"type": "last_week"}}, {{"type": "this_month"}},
  {{"type": "last_month"}}, {{"type": "last_days", "n": 30}}, {{"type": "last_weeks", "n": 2}} (whole weeks before this one),
  {{"type": "month", "month": "YYYY-MM"}}, {{"type": "day", "day": "YYYY-MM-DD"}},
  {{"type": "range", "start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}}. A month or day named without a year is the most
  recent one that is not after today. Do not work out dates for "last week" etc. yourself: use the types.
days: "all", "weekdays", "weekends", or one day name ("monday" ... "sunday") to count only those days.
by: group the answer: "day", "weekday", "week", "month", "site" (by website: only for visits, active_min, work_min,
  comms_min, leisure_min, other_min), "hour" (by time of day: only for commits, visits, sent). Questions starting with
  "which day / weekday / week / month / site / time of day" need by and order.
order: "most" or "least" first, for "which ... most / busiest / top / least / quietest". limit: how many rows (e.g. top 5).
compare: a second period, for "compare X and Y", "more in April than in March". Not together with by.

Rules of thumb:
- "Which week / month / weekday / site / time of day has the most (or least) X?", "my busiest (quietest) week", "my most
  common meeting day", "when am I ... the most?" (a weekday) -> by that, order "most" (or "least"); stat "total" or
  "average", never "max" or "min" (those are for the single highest or lowest day, without by).
- "per week", "by month", "each day", "show my X per ..." -> by, with no order.
- "More X this month than last month?", "X in April vs March" -> compare.
- "How long are my sessions" -> active_min (sessions counts them).
- insights is only for unusual / patterns / trends / changes; with it, give the measure the question names
  (browsing -> visits, meetings -> meeting_min, ...).
- Keep the period the question names, even with by.

Write only the fields that are needed."""

EXAMPLES = [
    ("How many commits did I make last week?", {"kind": "measure", "measure": "commits", "period": {"type": "last_week"}}),
    ("What's my average active time per day?", {"kind": "measure", "measure": "active_min", "stat": "average"}),
    ("Which day of the week am I most productive on?",
     {"kind": "measure", "measure": "work_min", "stat": "average", "by": "weekday", "order": "most"}),
    ("My top 3 leisure sites last month",
     {"kind": "measure", "measure": "leisure_min", "by": "site", "order": "most", "limit": 3, "period": {"type": "last_month"}}),
    ("Compare my work time in January and February",
     {"kind": "measure", "measure": "work_min", "period": {"type": "month", "month": "2026-01"}, "compare": {"type": "month", "month": "2026-02"}}),
    ("Which hours do I browse the web the most?", {"kind": "measure", "measure": "visits", "by": "hour", "order": "most"}),
    ("Earliest start I've had on a weekday", {"kind": "measure", "measure": "first_hour", "stat": "min", "days": "weekdays"}),
    ("Any unusual days?", {"kind": "insights", "insight_kinds": ["day"]}),
    ("What did I write in my journal?", {"kind": "unsupported", "reason": "the text of notes is never read"}),
    ("Who did I meet with most?", {"kind": "unsupported", "reason": "the people in meetings are not recorded"}),
]


def _system(today: date, first: date, last: date) -> str:
    measures = "\n".join(f"  {k}: {v[0]}" + (" (minutes)" if v[1] == "min" else " (a time of day)" if v[1] == "clock" else "")
                         for k, v in MEASURES.items())
    return SYSTEM.format(today=today, weekday=today.strftime("%A"), first=first, last=last, measures=measures)


def _in_schema_order(plan: dict) -> dict:
    """Ollama makes the model write the fields in the schema's order, so the examples must show them in that order too
    (an example with the period last teaches a model to reach the end before it has written a period)."""
    order = list(SCHEMA["properties"])
    return {k: plan[k] for k in sorted(plan, key=order.index)}


def _messages(question: str) -> list[dict]:
    """The examples as earlier turns of the conversation, then the question."""
    turns = []
    for q, p in EXAMPLES:
        turns += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(_in_schema_order(p))}]
    return turns + [{"role": "user", "content": question}]


def _clean(raw: dict) -> dict:
    """Drop empty fields a model tends to fill in ('none' periods, nulls, empty lists) so the checks see what was meant."""
    out = {k: v for k, v in raw.items() if v not in (None, "", [], {})}
    for key in ("period", "compare"):
        if isinstance(out.get(key), dict):
            out[key] = {k: v for k, v in out[key].items() if v not in (None, "")}
            if out[key].get("type") in (None, "all") and key == "compare":
                out.pop(key)
    if out.get("kind") != "insights":
        out.pop("insight_kinds", None)
    if out.get("kind") != "unsupported":
        out.pop("reason", None)
    if out.get("kind") == "unsupported":
        out = {"kind": "unsupported", "reason": out.get("reason") or "it is outside what is recorded"}
    if out.get("by") == "none":
        out.pop("limit", None)
    if out.get("by") not in (None, "none"):
        # Two slips the checks would refuse, with one obvious reading: the highest/lowest group is an order, not a stat,
        # and a grouped answer has no second period.
        if out.get("stat") in ("max", "min"):
            out.setdefault("order", "most" if out["stat"] == "max" else "least")
            out.pop("stat")
        out.pop("compare", None)
    return out


@dataclass
class Parsed:
    plan: Plan | None
    raw: dict | None              # what the parser wrote, before the checks
    source: str                   # "model", "model (2nd try)", "rules", "rules (model unavailable)"
    error: str = ""


def with_model(question: str, client, today: date, first: date, last: date) -> Parsed:
    system = _system(today, first, last)
    messages = _messages(question)
    raw = None
    for attempt in (1, 2):
        raw = _clean(client.json(system, messages, SCHEMA))
        try:
            return Parsed(plan_from_json(raw), raw, "model" if attempt == 1 else "model (2nd try)")
        except PlanError as e:
            if attempt == 2:
                return Parsed(None, raw, "model (2nd try)", str(e))
            messages = messages + [{"role": "assistant", "content": json.dumps(raw)},
                                   {"role": "user", "content": f"That plan was refused: {e}. Write a corrected plan for: {question}"}]
    raise AssertionError("unreachable")


def with_rules(question: str, today: date) -> Parsed:
    raw = rules.parse(question, today)
    try:
        return Parsed(plan_from_json(raw), raw, "rules")
    except PlanError as e:
        return Parsed(None, raw, "rules", str(e))


def understand(question: str, today: date, first: date, last: date, *, parser: str = "model", client=None) -> Parsed:
    """parser 'model' falls back to the rules (and says so) if the model cannot be reached; 'rules' never uses a model."""
    if parser == "rules":
        return with_rules(question, today)
    try:
        return with_model(question, client, today, first, last)
    except LLMError as e:
        p = with_rules(question, today)
        p.source, p.error = "rules (model unavailable)", p.error or str(e)
        return p
