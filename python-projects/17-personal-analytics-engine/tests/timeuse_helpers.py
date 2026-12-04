"""Small builders for time-use tests: events as rows, with the local offset given once."""
import pandas as pd

from src.model.timeuse import Params, compute

T0 = 1_767_600_000            # 2026-01-05 08:00 UTC, a Monday; 09:00 at +60
OFF = 60


def rows(*events, off=OFF):
    """events: (kind, start, end=None, category=None) with times as seconds after T0."""
    out = []
    for i, e in enumerate(events, 1):
        kind, start, *rest = e
        end = rest[0] if len(rest) > 0 else None
        cat = rest[1] if len(rest) > 1 else _default_cat(kind)
        out.append({"id": i, "kind": kind, "start_ts": T0 + start, "end_ts": None if end is None else T0 + end,
                    "tz_offset_min": off, "category": cat})
    return pd.DataFrame(out, columns=["id", "kind", "start_ts", "end_ts", "tz_offset_min", "category"])


def _default_cat(kind):
    return {"visit": "github.com", "commit": "repo", "note": "projects", "email_sent": "example.net",
            "email_received": "example.net", "meeting": "Work", "allday": "Holidays"}[kind]


def run(*events, params=Params(), off=OFF, classes=None):
    return compute(rows(*events, off=off), params, classes)


def seconds(tu, cls):
    seg = tu.segments[tu.segments["cls"] == cls]
    return int((seg["end_ts"] - seg["start_ts"]).sum())


def rel(pairs):
    return [tuple(int(x) - T0 for x in p) for p in pairs]
