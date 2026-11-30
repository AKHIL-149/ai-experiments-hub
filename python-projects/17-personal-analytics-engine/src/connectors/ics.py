"""Calendar export (.ics): one event per meeting, repeated meetings written out as the separate days they happened.

Kept: when, how long, the title (optional), how many attendees, which calendar. Dropped: location, description,
attendee names and addresses.

Recurrence is handled for the rules calendars actually write: DAILY, WEEKLY (with BYDAY), MONTHLY (by day of the
month, or "the 2nd Tuesday") and YEARLY, with INTERVAL, COUNT, UNTIL, EXDATE and moved single instances
(RECURRENCE-ID). A rule using anything else is not guessed at: only its first day is kept and a warning says so.
Repeats are written out only up to `horizon` (default: now), because the past is what gets analysed; a series
that starts after the horizon is kept as its single first day.
"""
import calendar
import hashlib
import re
import time
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.connectors.base import Connector, ConnectorError, Event
from src.core.tzutil import get_tz, offset_minutes

MAX_INSTANCES = 20000
WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
SUPPORTED_RULE_KEYS = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH", "WKST"}


# ---------------------------------------------------------------- reading the text

def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _split_outside_quotes(s: str, sep: str, maxsplit: int = -1) -> list[str]:
    out, cur, quoted = [], [], False
    for ch in s:
        if ch == '"':
            quoted = not quoted
        if ch == sep and not quoted and (maxsplit < 0 or len(out) < maxsplit):
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _parse_line(line: str):
    head_value = _split_outside_quotes(line, ":", 1)
    if len(head_value) != 2:
        return None
    head, value = head_value
    pieces = _split_outside_quotes(head, ";")
    params = {}
    for p in pieces[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.upper()] = v.strip('"')
    return pieces[0].upper(), params, value


def _unescape(v: str) -> str:
    return (v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\"))


def _components(text: str) -> tuple[list[dict], str | None]:
    """The VEVENTs of the file as {property: [(params, value), ...]}, and the calendar's own name."""
    events, current, depth, cal_name = [], None, 0, None
    for line in _unfold(text):
        parsed = _parse_line(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == "BEGIN":
            if value.upper() == "VEVENT":
                current, depth = {}, 0
            elif current is not None:
                depth += 1          # VALARM and the like inside an event: ignore their properties
        elif name == "END":
            if value.upper() == "VEVENT" and current is not None and depth == 0:
                events.append(current)
                current = None
            elif current is not None and depth > 0:
                depth -= 1
        elif current is not None and depth == 0:
            current.setdefault(name, []).append((params, value))
        elif current is None and name == "X-WR-CALNAME":
            cal_name = _unescape(value)
    return events, cal_name


# ---------------------------------------------------------------- dates

def _dt_value(value: str, params: dict, default_tz: tzinfo, warn) -> tuple[datetime, bool]:
    """(aware datetime, is_all_day)."""
    v = value.strip()
    if params.get("VALUE") == "DATE" or (len(v) == 8 and v.isdigit()):
        d = datetime.strptime(v[:8], "%Y%m%d")
        return d.replace(tzinfo=default_tz), True
    utc = v.endswith("Z")
    naive = datetime.strptime(v.rstrip("Z"), "%Y%m%dT%H%M%S")
    if utc:
        return naive.replace(tzinfo=timezone.utc), False
    tzid = params.get("TZID")
    if tzid:
        try:
            return naive.replace(tzinfo=ZoneInfo(tzid)), False
        except (ZoneInfoNotFoundError, ValueError):
            warn(f"unknown time zone '{tzid}': read as your own time zone")
    return naive.replace(tzinfo=default_tz), False


_DURATION = re.compile(r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def _duration(value: str) -> timedelta | None:
    m = _DURATION.match(value.strip())
    if not m:
        return None
    sign, w, d, h, mi, s = m.groups()
    td = timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0), seconds=int(s or 0))
    return -td if sign == "-" else td


# ---------------------------------------------------------------- recurrence

def _parse_rule(value: str) -> dict:
    rule = {}
    for part in value.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            rule[k.upper()] = v
    return rule


def _byday(spec: str) -> list[tuple[int | None, int]]:
    out = []
    for item in spec.split(","):
        m = re.match(r"^([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)$", item.strip().upper())
        if m:
            out.append((int(m.group(1)) if m.group(1) else None, WEEKDAYS[m.group(2)]))
    return out


def _month_days(year: int, month: int, bymonthday, byday) -> list[date]:
    last = calendar.monthrange(year, month)[1]
    days: set[int] = set()
    for n in bymonthday:
        d = n if n > 0 else last + 1 + n
        if 1 <= d <= last:
            days.add(d)
    for nth, wd in byday:
        matches = [d for d in range(1, last + 1) if date(year, month, d).weekday() == wd]
        if nth is None:
            days.update(matches)
        else:
            idx = nth - 1 if nth > 0 else nth
            if -len(matches) <= idx < len(matches) and nth != 0:
                days.add(matches[idx])
    return [date(year, month, d) for d in sorted(days)]


def _candidate_dates(start: date, rule: dict) -> Iterator[date]:
    """Dates of a rule in order, starting from the first one; the caller stops it."""
    freq = rule["FREQ"].upper()
    interval = max(1, int(rule.get("INTERVAL", 1)))
    byday = _byday(rule["BYDAY"]) if "BYDAY" in rule else []
    bymd = [int(x) for x in rule["BYMONTHDAY"].split(",") if x.strip("+-").isdigit()] if "BYMONTHDAY" in rule else []
    bymonth = [int(x) for x in rule["BYMONTH"].split(",") if x.isdigit()] if "BYMONTH" in rule else []
    k = 0
    while True:
        if freq == "DAILY":
            yield start + timedelta(days=k * interval)
        elif freq == "WEEKLY":
            monday = start - timedelta(days=start.weekday()) + timedelta(weeks=k * interval)
            wds = sorted({wd for _, wd in byday}) or [start.weekday()]
            for wd in wds:
                d = monday + timedelta(days=wd)
                if d >= start:
                    yield d
        elif freq == "MONTHLY":
            total = start.year * 12 + (start.month - 1) + k * interval
            year, month = divmod(total, 12)
            month += 1
            md = bymd or ([] if byday else [start.day])
            for d in _month_days(year, month, md, byday):
                if d >= start:
                    yield d
        elif freq == "YEARLY":
            year = start.year + k * interval
            months = bymonth or [start.month]
            md = bymd or ([] if byday else [start.day])
            for month in months:
                for d in _month_days(year, month, md, byday):
                    if d >= start:
                        yield d
        else:
            return
        k += 1


def _expand(start: datetime, rule: dict, horizon_ts: int, warn) -> list[datetime]:
    """Aware start datetimes of every occurrence up to `horizon_ts`; the wall-clock time is kept across DST."""
    unsupported = set(rule) - SUPPORTED_RULE_KEYS
    if "FREQ" not in rule or rule["FREQ"].upper() not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or unsupported:
        why = f"uses {', '.join(sorted(unsupported))}" if unsupported else "has an unknown frequency"
        warn(f"a repeating event ({rule.get('FREQ', '?')}) {why}: only its first day was kept")
        return [start]
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until_ts = None
    if "UNTIL" in rule:
        u = rule["UNTIL"]
        try:
            if len(u) == 8:
                until_ts = int(datetime.strptime(u, "%Y%m%d").replace(tzinfo=start.tzinfo, hour=23, minute=59, second=59).timestamp())
            else:
                dt = datetime.strptime(u.rstrip("Z"), "%Y%m%dT%H%M%S")
                until_ts = int(dt.replace(tzinfo=timezone.utc if u.endswith("Z") else start.tzinfo).timestamp())
        except ValueError:
            warn("a repeating event has an unreadable UNTIL: ignored")
    wall = start.replace(tzinfo=None)
    out: list[datetime] = []
    generated = 0
    for d in _candidate_dates(start.date(), rule):
        occurrence = datetime.combine(d, wall.time()).replace(tzinfo=start.tzinfo)
        ts = int(occurrence.timestamp())
        if ts > horizon_ts or (until_ts is not None and ts > until_ts):
            break
        generated += 1
        out.append(occurrence)
        if (count is not None and generated >= count):
            break
        if generated >= MAX_INSTANCES:
            warn(f"a repeating event was cut after {MAX_INSTANCES} occurrences")
            break
    return out or [start]


# ---------------------------------------------------------------- the connector

class IcsCalendar(Connector):
    kind = "ics"

    def __init__(self, path, *, keep_titles: bool = True, tz: str = "UTC", horizon: int | None = None):
        self.path = Path(path).expanduser()
        super().__init__(str(self.path.resolve()))
        self.keep_titles = keep_titles
        self.tz = get_tz(tz)
        self.horizon = int(time.time()) if horizon is None else horizon

    def options(self) -> dict:
        return {"keep_titles": self.keep_titles}

    def read(self) -> Iterator[Event]:
        if not self.path.is_file():
            raise ConnectorError(f"no such file: {self.path}")
        text = self.path.read_text(encoding="utf-8", errors="replace")
        if "BEGIN:VCALENDAR" not in text.upper():
            raise ConnectorError("not a calendar file (no BEGIN:VCALENDAR)")
        raw_events, cal_name = _components(text)
        calendar_name = cal_name or self.path.stem
        by_uid: dict[str, dict] = {}
        for i, ev in enumerate(raw_events):
            uid = self._first(ev, "UID") or "noid-" + hashlib.sha1(
                (self._first(ev, "SUMMARY") or "") .encode() + (self._first(ev, "DTSTART") or str(i)).encode()).hexdigest()[:16]
            slot = by_uid.setdefault(uid, {"master": None, "overrides": []})
            if "RECURRENCE-ID" in ev:
                slot["overrides"].append(ev)
            elif slot["master"] is None:
                slot["master"] = ev
            else:
                self.skip("duplicate event id")
        for uid, slot in by_uid.items():
            yield from self._series(uid, slot["master"], slot["overrides"], calendar_name)

    @staticmethod
    def _first(ev: dict, name: str):
        vals = ev.get(name)
        return vals[0][1] if vals else None

    def _when(self, ev: dict):
        """(start, end, all_day) as aware datetimes, or None when the event has no readable start."""
        if "DTSTART" not in ev:
            return None
        try:
            params, value = ev["DTSTART"][0]
            start, all_day = _dt_value(value, params, self.tz, self.warn)
            end = None
            if "DTEND" in ev:
                try:
                    p2, v2 = ev["DTEND"][0]
                    end, _ = _dt_value(v2, p2, self.tz, self.warn)
                except ValueError:
                    end = None      # a garbled end does not cost the meeting itself
            elif "DURATION" in ev:
                d = _duration(ev["DURATION"][0][1])
                end = start + d if d else None
            if all_day and end is None:
                end = start + timedelta(days=1)
            if end is not None and end < start:
                end = None
            return start, end, all_day
        except ValueError:
            return None

    def _make(self, ev: dict, ext_id: str, start: datetime, end: datetime | None, all_day: bool, calendar_name: str,
              recurring: bool) -> Event:
        start_ts = int(start.timestamp())
        end_ts = int(end.timestamp()) if end is not None else None
        attendees = len(ev.get("ATTENDEE", []))
        title = _unescape(self._first(ev, "SUMMARY") or "") or None
        transp = (self._first(ev, "TRANSP") or "OPAQUE").upper()
        return Event(
            kind="allday" if all_day else "meeting", ext_id=ext_id, start_ts=start_ts, end_ts=end_ts,
            tz_offset_min=offset_minutes(start_ts, self.tz), title=title if self.keep_titles else None,
            category=calendar_name, value=float(attendees),
            meta={"attendees": attendees, "recurring": recurring, "busy": transp != "TRANSPARENT"},
        )

    def _series(self, uid: str, master: dict | None, overrides: list[dict], calendar_name: str) -> Iterator[Event]:
        moved: dict[int, dict] = {}   # original start (epoch) -> the override event
        for ov in overrides:
            try:
                p, v = ov["RECURRENCE-ID"][0]
                rid, _ = _dt_value(v, p, self.tz, self.warn)
                moved[int(rid.timestamp())] = ov
            except ValueError:
                self.skip("unreadable RECURRENCE-ID")
        if master is None:
            # overrides of a series whose master is not in the file: keep them as the single events they are
            for rid_ts, ov in moved.items():
                yield from self._single(ov, f"{uid}|{rid_ts}", calendar_name, recurring=True)
            return
        if "RRULE" not in master:
            yield from self._single(master, uid, calendar_name, recurring=False)
            return
        when = self._when(master)
        if when is None:
            self.skip("event without a readable start")
            return
        start, end, all_day = when
        if (self._first(master, "STATUS") or "").upper() == "CANCELLED":
            self.skip("cancelled")
            return
        length = (end - start) if end is not None else None
        ex_stamps, ex_days = self._exdates(master)
        for occ in _expand(start, _parse_rule(self._first(master, "RRULE")), self.horizon, self.warn):
            occ_ts = int(occ.timestamp())
            if occ_ts in ex_stamps or occ.date() in ex_days:
                self.skip("excluded repeat (EXDATE)")
                continue
            if occ_ts in moved:
                continue            # replaced by the override below
            ev_end = (occ + length) if length is not None else None
            yield self._make(master, f"{uid}|{occ_ts}", occ, ev_end, all_day, calendar_name, True)
        for rid_ts, ov in moved.items():
            yield from self._single(ov, f"{uid}|{rid_ts}", calendar_name, recurring=True)

    def _exdates(self, master: dict) -> tuple[set, set]:
        """(epochs of excluded date-times, excluded calendar days): a date-only EXDATE removes that whole day's repeat."""
        stamps: set = set()
        days: set = set()
        for params, value in master.get("EXDATE", []):
            for piece in value.split(","):
                try:
                    dt, is_date = _dt_value(piece, params, self.tz, self.warn)
                except ValueError:
                    continue
                if is_date:
                    days.add(dt.date())
                else:
                    stamps.add(int(dt.timestamp()))
        return stamps, days

    def _single(self, ev: dict, ext_id: str, calendar_name: str, recurring: bool) -> Iterator[Event]:
        if (self._first(ev, "STATUS") or "").upper() == "CANCELLED":
            self.skip("cancelled")
            return
        when = self._when(ev)
        if when is None:
            self.skip("event without a readable start")
            return
        start, end, all_day = when
        yield self._make(ev, ext_id, start, end, all_day, calendar_name, recurring)
