"""A query plan: what a question asks for, in a small closed vocabulary that code can check and run.

The model (or the keyword parser) only fills this in. It never computes a number and never does date arithmetic: a period is
written as "last_week" or "month 2026-03", and code turns that into days. Anything that does not fit the vocabulary is
"unsupported", with the reason in words, rather than squeezed into something close.
"""
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

MEASURES = {
    # name: (what it is, unit, kind) - kind "amount": a quiet day is 0 and days add up; "time": a time of day; "item": per reply / note
    "work_min": ("time on work", "min", "amount"),
    "comms_min": ("time on email and chat", "min", "amount"),
    "leisure_min": ("time on leisure sites", "min", "amount"),
    "other_min": ("time on other sites", "min", "amount"),
    "meeting_min": ("time in meetings", "min", "amount"),
    "active_min": ("active time", "min", "amount"),
    "focus_min": ("time in focus blocks", "min", "amount"),
    "focus_blocks": ("focus blocks", "count", "amount"),
    "sessions": ("sessions", "count", "amount"),
    "commits": ("commits", "count", "amount"),
    "visits": ("page visits", "count", "amount"),
    "notes": ("notes edited", "count", "amount"),
    "sent": ("emails sent", "count", "amount"),
    "meetings": ("meetings", "count", "amount"),
    "first_hour": ("first activity of the day", "clock", "time"),
    "last_hour": ("last activity of the day", "clock", "time"),
    "reply_min": ("time to reply to an email", "min", "item"),
    "note_words": ("length of an edited note", "words", "item"),
}
Measure = Literal[tuple(MEASURES)]
BY_SITE = {"visits", "active_min", "work_min", "comms_min", "leisure_min", "other_min"}      # can be split by domain
BY_HOUR = {"commits": "commits", "visits": "visits", "sent": "sent"}                        # counted per 3-hour block
INSIGHT_KINDS = ("trend", "change", "weekday", "hours", "week", "day")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class PlanError(ValueError):
    """The plan is well-formed JSON but asks for something that cannot be computed (message is safe to show)."""


class Period(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["all", "last_days", "last_weeks", "this_week", "last_week", "this_month", "last_month", "month", "day", "range"] = "all"
    n: int | None = Field(default=None, ge=1, le=3660, description="for last_days / last_weeks")
    month: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$", description="for month: YYYY-MM")
    day: date | None = Field(default=None, description="for day")
    start: date | None = Field(default=None, description="for range (first day)")
    end: date | None = Field(default=None, description="for range (last day, included)")

    @model_validator(mode="after")
    def _fields_for_type(self):
        need = {"last_days": ["n"], "last_weeks": ["n"], "month": ["month"], "day": ["day"], "range": ["start", "end"]}.get(self.type, [])
        missing = [f for f in need if getattr(self, f) is None]
        if missing:
            raise ValueError(f"period {self.type} needs {', '.join(missing)}")
        if self.type == "range" and self.start > self.end:
            raise ValueError("period range starts after it ends")
        if self.type == "month":
            y, m = map(int, self.month.split("-"))
            if not 1 <= m <= 12:
                raise ValueError(f"no month {self.month}")
        return self

    def resolve(self, today: date, first: date) -> tuple[date, date]:
        """The first and last day (both included), with `today` as the last day that counts and `first` the first day of data."""
        t = self.type
        monday = today - timedelta(days=today.weekday())
        if t == "all":
            return first, today
        if t == "last_days":
            return today - timedelta(days=self.n - 1), today
        if t == "last_weeks":                                  # whole weeks before this one
            return monday - timedelta(weeks=self.n), monday - timedelta(days=1)
        if t == "this_week":
            return monday, today
        if t == "last_week":
            return monday - timedelta(weeks=1), monday - timedelta(days=1)
        if t in ("this_month", "last_month", "month"):
            if t == "month":
                y, m = map(int, self.month.split("-"))
            else:
                y, m = today.year, today.month
                if t == "last_month":
                    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
            start = date(y, m, 1)
            end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
            return start, min(end, today) if t == "this_month" else end
        if t == "day":
            return self.day, self.day
        return self.start, self.end


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["measure", "insights", "unsupported"]
    measure: Measure | None = None
    stat: Literal["total", "average", "median", "max", "min"] | None = None     # None: total for amounts, else average
    period: Period = Field(default_factory=Period)
    days: Literal["all", "weekdays", "weekends", *WEEKDAYS] = "all"
    by: Literal["none", "day", "weekday", "week", "month", "site", "hour"] = "none"
    order: Literal["none", "most", "least"] = "none"
    limit: int | None = Field(default=None, ge=1, le=100)
    compare: Period | None = None
    insight_kinds: list[Literal[INSIGHT_KINDS]] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=300, description="for unsupported: why it cannot be answered from this data")

    def checked(self) -> "Plan":
        """Raise PlanError for combinations that cannot be computed; return the plan with harmless gaps filled."""
        if self.kind == "unsupported":
            return self
        if self.kind == "measure" and self.measure is None:
            raise PlanError("the plan does not say what to measure")
        if self.kind == "insights":
            self.stat = self.stat or "total"
            return self
        m = self.measure
        kind = MEASURES[m][2]
        if self.stat is None:
            self.stat = "total" if kind == "amount" or self.by in ("site", "hour") else "average"
        if self.stat == "total" and kind != "amount" and self.by not in ("site", "hour"):
            raise PlanError(f"{MEASURES[m][0]} cannot be added up; ask for an average, median, highest or lowest")
        if self.by == "site" and m not in BY_SITE:
            raise PlanError(f"{MEASURES[m][0]} cannot be split by site (that works for visits and time on sites)")
        if self.by == "hour" and m not in BY_HOUR:
            raise PlanError(f"{MEASURES[m][0]} cannot be split by time of day (that works for commits, visits and emails sent)")
        if self.by in ("site", "hour") and self.stat not in ("total", "average"):
            raise PlanError(f"by {'site' if self.by == 'site' else 'time of day'}, only a total or an average per day can be given")
        if self.compare is not None and self.by != "none":
            raise PlanError("a comparison of two periods cannot also be grouped")
        if self.limit is not None and self.by == "none":
            raise PlanError("a limit needs a grouping (by day, week, site...)")
        return self


def plan_from_json(value: dict) -> Plan:
    """Validate a plan written by a parser; PlanError with a short message if it does not fit."""
    try:
        return Plan.model_validate(value).checked()
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(x) for x in first["loc"]) or "plan"
        raise PlanError(f"{where}: {first['msg']}") from e


def plan_schema() -> dict:
    """The JSON schema given to the model, so its answer has the right shape."""
    return Plan.model_json_schema()
