"""A slow, plain second-by-second version of the time-use rules, to check the real one against.

It shares only the written rules with src/model/timeuse.py, not its code: ownership is painted one second at a time (meetings
painted last, so they win), sessions come from comparing every pair of events, and focus blocks from runs of painted seconds.
"""
import numpy as np

ACTIVITY = ("visit", "commit", "note", "email_sent")
IDLE, WORK, GLANCE, OTHER, MEETING = 0, 1, 2, 3, 4


def _end(e, p):
    """When the model considers an event over."""
    if e["kind"] == "visit":
        return e["start_ts"] + (min(max(e["end_ts"] - e["start_ts"], 0), p.visit_cap_s) if e["end_ts"] is not None else 0)
    if e["kind"] == "meeting":
        return e["end_ts"] if e["end_ts"] is not None else e["start_ts"] + p.meeting_default_s
    return e["start_ts"]


def _records(events):
    recs = []
    for r in events.itertuples(index=False):
        end = None if r.end_ts is None or r.end_ts != r.end_ts else int(r.end_ts)
        recs.append({"id": int(r.id), "kind": r.kind, "start_ts": int(r.start_ts), "end_ts": end, "category": r.category})
    return recs


def paint(events, p, classes):
    """Per second from the earliest start: the owner's class, whether it is a glance, and which event owns it."""
    recs = [e for e in _records(events) if e["kind"] in ACTIVITY + ("meeting",)]
    t0 = min(e["start_ts"] for e in recs)
    t1 = max(max(_end(e, p), e["start_ts"]) for e in recs) + p.credit_s + 1
    cls = np.full(t1 - t0, None, dtype=object)
    label = np.zeros(t1 - t0, dtype=np.int8)
    owner = np.full(t1 - t0, -1, dtype=np.int64)
    acts = sorted((e for e in recs if e["kind"] in ACTIVITY), key=lambda e: (e["start_ts"], e["id"]))
    for i, e in enumerate(acts):
        nxt = acts[i + 1]["start_ts"] if i + 1 < len(acts) else 1 << 62
        stop = min(nxt, _end(e, p) + p.credit_s)
        c = classes.of_event(e["kind"], e["category"])
        dur = None if e["end_ts"] is None else e["end_ts"] - e["start_ts"]
        is_glance = e["kind"] == "visit" and c != "work" and dur is not None and 0 < dur < p.glance_s
        for t in range(e["start_ts"], stop):
            cls[t - t0] = c
            label[t - t0] = WORK if c == "work" else (GLANCE if is_glance else OTHER)
            owner[t - t0] = e["id"]
    for e in recs:
        if e["kind"] == "meeting":
            for t in range(e["start_ts"], _end(e, p)):
                cls[t - t0] = "meeting"
                label[t - t0] = MEETING
                owner[t - t0] = -2
    return t0, cls, label, owner


def class_seconds(events, p, classes):
    _, cls, _, _ = paint(events, p, classes)
    out = {}
    for c in cls:
        if c is not None:
            out[c] = out.get(c, 0) + 1
    return out


def sessions(events, p):
    """Groups of event ids: two events are linked when the later starts within session_gap_s of the earlier one's end."""
    recs = sorted((e for e in _records(events) if e["kind"] in ACTIVITY + ("meeting",)), key=lambda e: (e["start_ts"], e["id"]))
    parent = list(range(len(recs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(recs)):
        for j in range(i + 1, len(recs)):
            if recs[j]["start_ts"] - _end(recs[i], p) <= p.session_gap_s:
                parent[find(j)] = find(i)
    groups = {}
    for i, e in enumerate(recs):
        groups.setdefault(find(i), []).append(e)
    return sorted((min(e["start_ts"] for e in g), len(g)) for g in groups.values())


def focus(events, p, classes):
    """Focus blocks as (start, end, glances), read off runs of painted seconds."""
    t0, _, label, owner = paint(events, p, classes)
    runs = []                       # (start, end, label) for each stretch owned by one event (meetings merge into one run)
    i, n = 0, len(label)
    while i < n:
        j = i
        while j + 1 < n and label[j + 1] == label[i] and owner[j + 1] == owner[i]:
            j += 1
        if label[i] != IDLE:
            runs.append((t0 + i, t0 + j + 1, int(label[i])))
        i = j + 1
    blocks = []
    k = 0
    while k < len(runs):
        if runs[k][2] != WORK:
            k += 1
            continue
        start, end, glances = runs[k][0], runs[k][1], 0
        reach, waiting = end, 0
        k += 1
        while k < len(runs) and runs[k][0] - reach <= p.focus_gap_s and runs[k][2] in (WORK, GLANCE):
            if runs[k][2] == WORK:
                end = reach = runs[k][1]
                glances += waiting
                waiting = 0
            else:
                reach = runs[k][1]
                waiting += 1
            k += 1
        if end - start >= p.focus_min_s:
            blocks.append((start, end, glances))
    return blocks
