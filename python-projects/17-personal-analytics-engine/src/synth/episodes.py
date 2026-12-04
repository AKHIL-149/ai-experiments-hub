"""Scripted days where the right answer is known because it was written first.

The synthetic person (persona.py) plants weekly rhythms and trends but no sessions or focus blocks: its visits are random
moments. To score the time-use model on *structure* this builds episodes whose sessions, focus blocks and owned time follow from
how they were built, with seeded randomness in every length and gap:

    focus        one stretch of work (visits, commits, notes) with small gaps                  -> 1 session, 1 focus block
    glance       the same with a few quick (< glance_s) non-work visits between the work       -> 1 block that counts the glances
    scatter      work and long (or unrecorded-length) leisure visits alternating                -> 1 session, no block
    split        work, one sent email, work (each side long enough)                            -> 1 session, 2 blocks
    idle_break   work, an idle gap just over focus_gap_s, work                                 -> 1 session, 2 blocks
    sandwich     work, a meeting, work (each side too short on its own)                        -> 1 session, no block, exact meeting time
    meetings     overlapping, touching and open-ended meetings, with browsing inside them      -> 1 session, meeting time counted once
    midnight     a focus episode across local midnight                                         -> 1 block, its time split over two days

Between episodes there is more than a session gap, and received email and all-day entries are scattered anywhere (they are not
activity and must change nothing). Nothing here touches the real files or the persona.
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from src.model.classes import Classes
from src.model.timeuse import Params

WORK_DOMAINS = ("github.com", "stackoverflow.com", "docs.python.org")
LEISURE_DOMAINS = ("youtube.com", "reddit.com")
EPISODE_TYPES = ("focus", "glance", "scatter", "split", "idle_break", "sandwich", "meetings")
ACTIVITY = ("visit", "commit", "note", "email_sent")


@dataclass
class Plan:
    events: pd.DataFrame
    params: Params
    tz_offset_min: int
    segments: list = field(default_factory=list)    # (start, end, class): who owned each stretch, from the construction
    sessions: list = field(default_factory=list)    # (start, end)
    focus: list = field(default_factory=list)       # (start, end, glances)
    episodes: list = field(default_factory=list)    # (type, start)


def segments_of(events: list[dict], p: Params, meetings: list[tuple[int, int]], classes: Classes) -> list[tuple[int, int, str]]:
    """Owned time for planned events, written as plainly as the definition reads (one event at a time, meetings cut out)."""
    acts = sorted((e for e in events if e["kind"] in ACTIVITY), key=lambda e: e["start_ts"])
    out = []
    for i, e in enumerate(acts):
        s = e["start_ts"]
        seen = 0 if e["end_ts"] is None or e["kind"] != "visit" else min(max(e["end_ts"] - s, 0), p.visit_cap_s)
        stop = min(acts[i + 1]["start_ts"] if i + 1 < len(acts) else 1 << 60, s + seen + p.credit_s)
        pieces = [(s, stop)]
        for ms, me in meetings:
            nxt = []
            for a, b in pieces:
                if me <= a or ms >= b:
                    nxt.append((a, b))
                else:
                    if ms > a:
                        nxt.append((a, ms))
                    if me < b:
                        nxt.append((me, b))
            pieces = nxt
        out += [(a, b, classes.of_event(e["kind"], e["category"])) for a, b in pieces if b > a]
    out += [(ms, me, "meeting") for ms, me in meetings]
    return out


class _Builder:
    def __init__(self, rng: np.random.Generator, params: Params):
        if not (params.credit_s >= 60 and params.credit_s + params.focus_gap_s <= params.session_gap_s
                and 20 <= params.glance_s <= 120 and params.focus_min_s >= 900):
            raise ValueError("these parameters leave no room for the scripted episodes")
        self.rng, self.p = rng, params
        self.events: list[dict] = []

    def add(self, kind, start, dur=None, cat=None):
        self.events.append({"kind": kind, "start_ts": int(start), "end_ts": None if dur is None else int(start + dur), "category": cat})

    def work_event(self, t):
        """One work event at t: a visit to a work site with a recorded length, a commit or a note. Returns when it is over."""
        pick = self.rng.random()
        if pick < .65:
            dur = int(self.rng.integers(20, 121))
            self.add("visit", t, dur, WORK_DOMAINS[int(self.rng.integers(0, 3))])
            return t + dur
        if pick < .85:
            self.add("commit", t, None, "synth-repo")
        else:
            self.add("note", t, None, "projects")
        return t

    def work_run(self, t0, min_span, max_span):
        """Work events from t0 until at least min_span has passed; the idle time between them never passes focus_gap_s and no
        gap passes session_gap_s. Returns the time the last stretch of owned time ends."""
        p, rng = self.p, self.rng
        span = int(rng.integers(min_span, max_span + 1))
        t = int(t0)
        while True:
            end = self.work_event(t)
            if t - t0 >= span:
                return end + p.credit_s
            room = (end - t) + min(p.credit_s + p.focus_gap_s, p.session_gap_s)     # the next start can be this far on without a break
            step = room if rng.random() < .15 else int(rng.integers(30, room + 1))  # sometimes exactly the longest allowed
            t += min(step, max_span - (t - t0))     # never past max_span, so a run meant to be short really is

    # ---- episodes: each returns what the model must find ----------------------------------------------------------
    def focus(self, t0):
        end = self.work_run(t0, self.p.focus_min_s, self.p.focus_min_s + 1800)
        return dict(sessions=[(t0, end)], focus=[(t0, end, 0)], end=end)

    def glance(self, t0):
        p, rng = self.p, self.rng
        mark = len(self.events)
        end = self.work_run(t0, p.focus_min_s, p.focus_min_s + 1500)
        starts = sorted(e["start_ts"] for e in self.events[mark:])
        want = int(rng.integers(1, 4))
        placed, used = 0, []
        for j in rng.permutation(len(starts) - 1):
            if placed == want:
                break
            lo, hi = starts[j], starts[j + 1]
            if hi - lo < 100:
                continue
            g = hi - int(rng.integers(5, 60))               # late in the gap, so the work after it follows without a break
            if any(abs(g - u) < 70 for u in used):
                continue
            self.add("visit", g, int(rng.integers(10, p.glance_s)), LEISURE_DOMAINS[int(rng.integers(0, 2))])
            used.append(g)
            placed += 1
        return dict(sessions=[(t0, end)], focus=[(t0, end, placed)], end=end)

    def scatter(self, t0):
        rng = self.rng
        t = int(t0)
        for _ in range(int(rng.integers(5, 10))):
            self.work_event(t)
            t += int(rng.integers(60, 240))
            long_visit = rng.random() < .5
            self.add("visit", t, int(rng.integers(150, 301)) if long_visit else None, LEISURE_DOMAINS[int(rng.integers(0, 2))])
            t += int(rng.integers(60, 240))
        return dict(sessions=None, focus=[], end=None)         # the session is read from the owned time by the caller

    def split(self, t0):
        p, rng = self.p, self.rng
        a_end = self.work_run(t0, p.focus_min_s, p.focus_min_s + 900)
        mail = a_end + int(rng.integers(0, p.focus_gap_s + 1))
        self.add("email_sent", mail, None, "partner.example.net")
        b_start = mail + p.credit_s + int(rng.integers(0, p.focus_gap_s + 1))
        end = self.work_run(b_start, p.focus_min_s, p.focus_min_s + 900)
        return dict(sessions=[(t0, end)], focus=[(t0, a_end, 0), (b_start, end, 0)], end=end)

    def idle_break(self, t0):
        p, rng = self.p, self.rng
        a_end = self.work_run(t0, p.focus_min_s, p.focus_min_s + 900)
        b_start = a_end + int(rng.integers(p.focus_gap_s + 1, p.session_gap_s - p.credit_s + 1))
        end = self.work_run(b_start, p.focus_min_s, p.focus_min_s + 900)
        return dict(sessions=[(t0, end)], focus=[(t0, a_end, 0), (b_start, end, 0)], end=end)

    def sandwich(self, t0):
        p, rng = self.p, self.rng
        short = max(60, p.focus_min_s // 2 - 240)
        a_end = self.work_run(t0, short // 2, short)
        m_start = a_end + int(rng.integers(0, 100))
        m_len = int(rng.integers(1200, 3600))
        self.add("meeting", m_start, m_len, "Work")
        b_start = m_start + m_len + int(rng.integers(0, 100))
        end = self.work_run(b_start, short // 2, short)
        return dict(sessions=[(t0, end)], focus=[], end=end, meetings=[(m_start, m_start + m_len)])

    def meetings(self, t0):
        p, rng = self.p, self.rng
        t = int(t0)
        self.add("meeting", t, 3600, "Work")                  # 0:00 - 1:00
        self.add("meeting", t + 1800, 3600, "Work")           # 0:30 - 1:30 overlaps the first
        self.add("meeting", t + 5400, 1200, "Work")           # 1:30 - 1:50 touches the second
        self.add("meeting", t + 6600, None, "Work")           # 1:50 - no end recorded: the default length
        inside = t + int(rng.integers(300, 1200))             # browsing and a commit inside the first meeting
        self.add("visit", inside, 40, WORK_DOMAINS[0])
        self.add("commit", inside + int(rng.integers(60, 200)), None, "synth-repo")
        union = (t, t + 6600 + p.meeting_default_s)
        return dict(sessions=[union], focus=[], end=union[1], meetings=[union])


def scenario(seed: int, params: Params = Params(), *, days: int = 6, tz_offset_min: int = 60, classes: Classes | None = None) -> Plan:
    """A few days of scripted episodes shuffled into one events table, with what the model must find."""
    classes = classes or Classes()
    rng = np.random.default_rng(seed)
    b = _Builder(rng, params)
    plan = Plan(events=pd.DataFrame(), params=params, tz_offset_min=tz_offset_min)

    def place(kind, t0):
        before = len(b.events)
        out = getattr(b, kind)(t0)
        segs = segments_of(b.events[before:], params, out.get("meetings", []), classes)
        if out["sessions"] is None:
            out["sessions"] = [(min(s for s, _, _ in segs), max(e for _, e, _ in segs))]
            out["end"] = out["sessions"][0][1]
        plan.segments += segs
        plan.sessions += out["sessions"]
        plan.focus += out["focus"]
        plan.episodes.append((kind, int(t0)))
        return out["end"]

    day0 = 20_000                                           # a day number; the local midnight of day d is d*86400 - offset
    for d in range(days):
        midnight = (day0 + d) * 86400 - tz_offset_min * 60
        cursor = midnight + 8 * 3600 + int(rng.integers(0, 3600))
        last_end = None
        for k in rng.permutation(len(EPISODE_TYPES))[: int(rng.integers(3, 6))]:
            last_end = place(EPISODE_TYPES[int(k)], cursor)
            cursor = last_end + params.session_gap_s + 1 + int(rng.integers(0, 5400))
            if cursor > midnight + 21 * 3600:
                break
        t0 = midnight + 86400 - int(rng.integers(600, 1200))     # a focus episode that must run across the next local midnight
        if d % 3 == 1 and (last_end is None or last_end + params.session_gap_s + 1 < t0):
            place("focus", t0)
            plan.episodes[-1] = ("midnight", t0)
        for _ in range(int(rng.integers(3, 9))):                 # mail that arrived: not activity, anywhere, even inside a session
            b.add("email_received", midnight + int(rng.integers(0, 86400)), None, "acme.example.com")
        if rng.random() < .5:
            b.add("allday", midnight, 86400, "Holidays")

    ev = pd.DataFrame(b.events)
    ev["tz_offset_min"] = tz_offset_min
    ev = ev.sample(frac=1, random_state=seed).reset_index(drop=True)      # the model must not depend on row order
    ev.insert(0, "id", np.arange(1, len(ev) + 1) * 3 + 7)                  # ids neither 1..n nor in time order
    plan.events = ev
    plan.segments.sort()
    plan.sessions.sort()
    plan.focus.sort()
    return plan
