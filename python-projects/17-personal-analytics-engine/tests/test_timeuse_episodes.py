"""The time-use model against answers known in advance: scripted episodes, and a slow second-by-second version of the rules."""
from collections import Counter

import numpy as np
import pandas as pd
import pytest

from src.model.classes import CLASSES, Classes
from src.model.timeuse import Params, compute
from src.synth.episodes import EPISODE_TYPES, scenario
from tests import timeuse_oracle as oracle

VARIANTS = [
    Params(),
    Params(session_gap_s=1200, credit_s=120, focus_gap_s=480, focus_min_s=1200, glance_s=45, visit_cap_s=900),
    Params(session_gap_s=600, credit_s=60, focus_gap_s=300, focus_min_s=900, glance_s=20, meeting_default_s=3600),
    Params(session_gap_s=1800, credit_s=300, focus_gap_s=900, focus_min_s=2400, glance_s=120),
]


def class_totals(segments):
    secs = Counter()
    for s, e, c in segments:
        secs[c] += e - s
    return dict(secs)


def model_totals(tu):
    seg = tu.segments
    return {c: int(v) for c, v in (seg["end_ts"] - seg["start_ts"]).groupby(seg["cls"]).sum().items()}


def split_by_local_day(segments, offset_min, day_start_h=0):
    out = Counter()
    shift = offset_min * 60 - day_start_h * 3600
    for s, e, c in segments:
        while s < e:
            d = (s + shift) // 86400
            edge = (d + 1) * 86400 - shift
            out[(d, c)] += min(e, edge) - s
            s = min(e, edge)
    return out


@pytest.mark.parametrize("seed", range(40))
def test_scripted_days_are_read_exactly(seed):
    plan = scenario(seed)
    tu = compute(plan.events, plan.params)
    assert sorted(zip(tu.sessions["start_ts"], tu.sessions["end_ts"])) == plan.sessions
    assert sorted(zip(tu.focus["start_ts"], tu.focus["end_ts"], tu.focus["glances"])) == plan.focus
    assert model_totals(tu) == class_totals(plan.segments)


@pytest.mark.parametrize("variant", range(len(VARIANTS)))
@pytest.mark.parametrize("seed", range(12))
def test_scripted_days_under_other_settings(variant, seed):
    p = VARIANTS[variant]
    plan = scenario(1000 + seed, p)
    tu = compute(plan.events, p)
    assert sorted(zip(tu.sessions["start_ts"], tu.sessions["end_ts"])) == plan.sessions
    assert sorted(zip(tu.focus["start_ts"], tu.focus["end_ts"], tu.focus["glances"])) == plan.focus
    assert model_totals(tu) == class_totals(plan.segments)


@pytest.mark.parametrize("day_start", [0, 4])
@pytest.mark.parametrize("seed", range(10))
def test_scripted_days_are_split_into_local_days_exactly(seed, day_start):
    p = Params(day_start_hour=day_start)
    plan = scenario(2000 + seed, p)
    tu = compute(plan.events, p)
    want = split_by_local_day(plan.segments, plan.tz_offset_min, day_start)
    daily = tu.daily.assign(d=[(d - pd.Timestamp("1970-01-01").date()).days for d in tu.daily["date"]])
    for row in daily.itertuples(index=False):
        for c in CLASSES:
            assert round(getattr(row, f"{c}_min") * 60) == want.get((row.d, c), 0), (row.date, c)


def test_the_scripts_cover_what_they_claim():
    """So the exact-match tests above cannot pass by having nothing to check."""
    kinds, glance_blocks, focus_blocks, crossing = Counter(), 0, 0, 0
    for seed in range(40):
        plan = scenario(seed)
        kinds.update(k for k, _ in plan.episodes)
        focus_blocks += len(plan.focus)
        glance_blocks += sum(1 for f in plan.focus if f[2] > 0)
        crossing += sum(1 for s, e, _ in plan.focus if (s + 3600) // 86400 != (e - 1 + 3600) // 86400)
    assert set(kinds) == set(EPISODE_TYPES) | {"midnight"} and min(kinds.values()) >= 20
    assert focus_blocks > 300 and glance_blocks > 30 and crossing >= 20


def test_mail_received_and_all_day_entries_change_nothing():
    plan = scenario(77)
    ev = plan.events
    quiet = ev[~ev["kind"].isin(["email_received", "allday"])]
    assert len(quiet) < len(ev)
    a, b = compute(ev), compute(quiet)
    assert a.sessions.equals(b.sessions) and a.focus.equals(b.focus) and a.segments.equals(b.segments)


# ---------------------------------------------------------------- against the slow version, on messy random events
def messy(seed):
    """Overlapping visits, ties, open-ended and overlapping meetings, every kind, a few clusters: anything the rules allow."""
    rng = np.random.default_rng(seed)
    rows, base = [], 1_800_000_000
    domains = ["github.com", "youtube.com", "unknown.example", "mail.google.com", None]
    for c in range(int(rng.integers(1, 4))):
        t = base + c * int(rng.integers(2000, 6000))
        for _ in range(int(rng.integers(2, 25))):
            t += int(rng.choice([0, 0, rng.integers(1, 120), rng.integers(100, 900), rng.integers(800, 1100)]))
            kind = str(rng.choice(["visit", "visit", "visit", "commit", "note", "email_sent", "email_received", "meeting"]))
            end = None
            if kind == "visit" and rng.random() < .8:
                end = t + int(rng.choice([0, rng.integers(1, 90), rng.integers(30, 4000)]))
            if kind == "meeting" and rng.random() < .85:
                end = t + int(rng.choice([0, rng.integers(60, 3600)]))
            if kind == "visit":
                cat = domains[int(rng.integers(0, len(domains)))]            # None too: a visit with no domain
            elif kind == "note":
                cat = str(rng.choice(["journal", "projects"]))
            else:
                cat = {"commit": "repo", "email_sent": "x.org", "email_received": "x.org", "meeting": "Work"}[kind]
            rows.append({"id": len(rows) + 1, "kind": kind, "start_ts": t, "end_ts": end, "tz_offset_min": 60, "category": cat})
        if rng.random() < .6:                  # a burst of work with quick looks elsewhere: where focus blocks and glances happen
            for _ in range(int(rng.integers(6, 25))):
                t += int(rng.integers(0, 240))
                pick = rng.random()
                if pick < .55:
                    rows.append({"id": len(rows) + 1, "kind": "visit", "start_ts": t, "end_ts": t + int(rng.integers(0, 200)),
                                 "tz_offset_min": 60, "category": "github.com"})
                elif pick < .75:
                    rows.append({"id": len(rows) + 1, "kind": "commit", "start_ts": t, "end_ts": None, "tz_offset_min": 60, "category": "repo"})
                else:
                    rows.append({"id": len(rows) + 1, "kind": "visit", "start_ts": t, "end_ts": t + int(rng.integers(0, 90)),
                                 "tz_offset_min": 60, "category": str(rng.choice(["youtube.com", "unknown.example"]))})
        if rng.random() < .3:                  # a long page view with a meeting in the middle of it: its time is cut in two
            t += int(rng.integers(300, 900))
            rows.append({"id": len(rows) + 1, "kind": "visit", "start_ts": t, "end_ts": t + int(rng.integers(900, 3000)),
                         "tz_offset_min": 60, "category": str(rng.choice(["github.com", "youtube.com"]))})
            rows.append({"id": len(rows) + 1, "kind": "meeting", "start_ts": t + int(rng.integers(60, 300)),
                         "end_ts": t + int(rng.integers(400, 800)), "tz_offset_min": 60, "category": "Work"})
            t += 3000
    return pd.DataFrame(rows).sample(frac=1, random_state=seed).reset_index(drop=True)


SMALL = Params(focus_min_s=300, focus_gap_s=300, credit_s=120, session_gap_s=600, glance_s=60, visit_cap_s=1200)


@pytest.mark.parametrize("params", [Params(), SMALL], ids=["default", "small"])
@pytest.mark.parametrize("seed", range(150))
def test_against_the_slow_version(seed, params):
    ev = messy(seed)
    if not ev["kind"].isin(["visit", "commit", "note", "email_sent", "meeting"]).any():
        return
    classes = Classes()
    tu = compute(ev, params, classes)
    assert model_totals(tu) == oracle.class_seconds(ev, params, classes)
    assert sorted(zip(tu.sessions["start_ts"], tu.sessions["n_events"])) == oracle.sessions(ev, params)
    assert sorted(zip(tu.focus["start_ts"], tu.focus["end_ts"], tu.focus["glances"])) == oracle.focus(ev, params, classes)


def test_the_slow_version_has_things_to_compare():
    found = Counter()
    for seed in range(150):
        ev = messy(seed)
        if not ev["kind"].isin(["visit", "commit", "note", "email_sent", "meeting"]).any():
            continue
        tu = compute(ev, SMALL)
        found["focus"] += len(tu.focus)
        found["glances"] += int(tu.focus["glances"].sum())
        found["multi_session"] += int(len(tu.sessions) > 1)
        found["meeting"] += int((tu.segments["cls"] == "meeting").any())
        found["cut_by_meeting"] += int(tu.segments.duplicated("event_id").any())
    assert found["focus"] > 50 and found["glances"] > 5 and found["multi_session"] > 50 and found["meeting"] > 50 and found["cut_by_meeting"] > 5
