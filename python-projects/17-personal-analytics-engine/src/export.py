"""Everything the tool knows, read once: the day table, the events as stored, and the analyses worked out from them on first
use. `export` writes it all to one zip (your data is yours to take elsewhere); the web app serves it.

The zip holds plain CSV and JSON, documented in its README.txt. Text cells that a spreadsheet would run as a formula
(starting with = + - @, a tab or a carriage return) get a leading apostrophe, so opening events.csv in a spreadsheet
cannot run anything a page title or a calendar entry smuggled in.
"""
import csv
import io
import json
import math
import threading
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from src.insights.metrics import DEFAULT_PARAMS, Data, build
from src.model.classes import Classes

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
ZIP_TIME = (2000, 1, 1, 0, 0, 0)            # every entry gets the same time, so the same data gives the same file
N_PERM = 999


def plain(value):
    """A value JSON can hold: numpy numbers as numbers, dates as text, NaN and infinity as null; lists and dicts walked."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, pd.DataFrame):
        return [plain(r) for r in value.to_dict(orient="records")]
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        v = float(value)
        return None if math.isnan(v) or math.isinf(v) else v
    if value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def safe_cell(value):
    """A CSV cell that no spreadsheet will run as a formula."""
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    return value


def to_csv(frame: pd.DataFrame) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(list(frame.columns))
    for row in frame.itertuples(index=False):
        w.writerow(["" if (isinstance(v, float) and math.isnan(v)) else safe_cell(v) for v in row])
    return out.getvalue()


def _local(ts, offset_min) -> str | None:
    if ts is None or (isinstance(ts, float) and math.isnan(ts)):
        return None
    tz = timezone(timedelta(minutes=int(offset_min)))
    return datetime.fromtimestamp(int(ts), tz).isoformat()


@dataclass
class Snapshot:
    data: Data
    sources: list[dict]
    events: pd.DataFrame
    _cache: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @classmethod
    def read(cls, conn, classes: Classes | None = None) -> "Snapshot":
        data = build(conn, DEFAULT_PARAMS, classes)
        sources = [dict(r) for r in conn.execute(
            "SELECT s.id, s.kind, s.label, s.first_imported_at, s.last_imported_at, COUNT(e.id) AS events, "
            "MIN(e.start_ts) AS first_ts, MAX(e.start_ts) AS last_ts FROM sources s LEFT JOIN events e ON e.source_id = s.id "
            "GROUP BY s.id ORDER BY s.id")]
        for s in sources:
            for k in ("first_imported_at", "last_imported_at", "first_ts", "last_ts"):
                s[k] = datetime.fromtimestamp(s[k], timezone.utc).date().isoformat() if s[k] else None
        rows = conn.execute("SELECT e.id, s.kind AS source, e.kind, e.start_ts, e.end_ts, e.tz_offset_min, e.title, e.category, "
                            "e.value, e.meta FROM events e JOIN sources s ON s.id = e.source_id ORDER BY e.start_ts, e.id").fetchall()
        events = pd.DataFrame([dict(r) for r in rows], columns=["id", "source", "kind", "start_ts", "end_ts", "tz_offset_min",
                                                                "title", "category", "value", "meta"])
        return cls(data=data, sources=sources, events=events)

    @property
    def empty(self) -> bool:
        return self.data.n_days == 0

    def _once(self, key: str, make):
        """Work something out on first use and keep it; an error is kept too, as its message."""
        with self._lock:
            if key not in self._cache:
                try:
                    self._cache[key] = (make(), None)
                except ValueError as e:
                    self._cache[key] = (None, str(e))
            return self._cache[key]

    def insights(self):
        from src.insights.detect import analyze
        return self._once("insights", lambda: analyze(self.data, n_perm=N_PERM))

    def forecast(self):
        from src.forecast.backtest import run
        return self._once("forecast", lambda: run(self.data))

    def suggestions(self):
        from src.forecast.suggest import suggest
        return self._once("suggest", lambda: suggest(self.data, n_perm=N_PERM))


def insight_json(i, evidence: bool = False) -> dict:
    out = {"id": i.id, "kind": i.kind, "metric": i.metric, "statement": i.statement, "direction": i.direction,
           "effect": i.effect, "big_enough": i.big_enough, "where": i.where, "p": i.p, "q": i.q, "z": i.z, "method": i.method}
    if evidence:
        out["evidence"] = i.evidence
    return plain(out)


def events_table(events: pd.DataFrame) -> pd.DataFrame:
    """The events as stored, with times written in the local time they happened in."""
    e = events
    return pd.DataFrame({
        "id": e["id"], "source": e["source"], "kind": e["kind"],
        "start": [_local(t, o) for t, o in zip(e["start_ts"], e["tz_offset_min"])],
        "end": [_local(t, o) for t, o in zip(e["end_ts"], e["tz_offset_min"])],
        "title": e["title"], "category": e["category"], "value": e["value"], "extra": e["meta"]})


README = """Your data from the personal analytics engine, exported {when}.

events.csv     every event as stored: source, kind (visit, commit, meeting, note, email_sent, email_received ...), start and
               end in the local time they happened in, title (only if you imported titles), category (a domain, a folder,
               a calendar), value (seconds, lines, words, people), extra (the other stored fields, as JSON)
sources.csv    what was imported and when (the file paths themselves are never stored)
days.csv       one row per day: minutes of work, email and chat, leisure, other sites, meetings, focus, and the counts
insights.json  the findings that passed their tests, each with its size, p and q, and the rows it rests on
report.json    the numbers of a report over all the data
forecast.json  the next 7 days, the methods tried and how each did on held-out weeks
suggest.json   the comparisons written in advance and what each showed

Text cells starting with = + - @ have a ' in front, so a spreadsheet shows them instead of running them.
"""


def bundle(snap: Snapshot, *, when: str | None = None) -> bytes:
    """The zip: every file is built in memory; nothing is written until the caller writes the bytes."""
    from src.forecast.backtest import as_json as forecast_json
    from src.forecast.suggest import as_json as suggest_json
    from src.report.build import as_json as report_json
    from src.report.build import build_report
    files: dict[str, str] = {}
    files["README.txt"] = README.format(when=when or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    files["events.csv"] = to_csv(events_table(snap.events))
    files["sources.csv"] = to_csv(pd.DataFrame(snap.sources, columns=["id", "kind", "label", "first_imported_at",
                                                                      "last_imported_at", "events", "first_ts", "last_ts"]))
    files["days.csv"] = to_csv(snap.data.days.assign(date=snap.data.days["date"].astype(str)))
    if not snap.empty:
        report, err = snap.insights()
        files["insights.json"] = json.dumps(plain({"found": [insight_json(i, evidence=True) for i in report.found],
                                                   "tests": report.n_tests, "alpha": report.alpha}) if report else {"error": err},
                                            indent=1)
        files["report.json"] = json.dumps(plain(report_json(build_report(snap.data, "all", insights=report))), indent=1)
        b, err = snap.forecast()
        files["forecast.json"] = json.dumps(plain(forecast_json(b)) if b else {"error": err}, indent=1)
        s, err = snap.suggestions()
        files["suggest.json"] = json.dumps(plain(suggest_json(*s)) if s else {"error": err}, indent=1)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            z.writestr(info, text)
    return out.getvalue()
