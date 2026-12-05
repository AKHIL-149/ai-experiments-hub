"""A made-up person with a made-up life, written out as the real file formats the connectors read.

Why: the repository, the tests and the demo must not contain anyone's real browsing, mail or notes, and a real
life has no answer key. This generator plants known patterns (so detectors can be scored on whether they find
them) and known *non*-patterns (so they can be scored on whether they invent them), and writes `truth.json`
with what was planted and the counts each connector should find. The truth is computed from the generator's own
plan, never by running a connector.

Planted patterns (day numbers count from the start date, which must be a Monday):
  weekly_peak          commits cluster on Tuesday and Thursday mornings (09:00-12:00)
  trend_commits        daily commit volume rises: the expected rate goes from 3.0 to about 5.0 on a full-intensity day
  late_night_shift     from `change_day` the person also browses 23:00-02:00 on weekdays (no visits after 22:00 before it)
  dip_week             one whole week with about 20% of normal activity
  anomaly_day          one Friday of hundreds of leisure-site visits and no commits
  meeting_heavy_wednesday  Wednesdays carry several extra meetings
Planted non-patterns (nothing structured is put in them):
  email_reply_latency  how long replies take is random with no weekly or trend structure
  note_words           words per journal note is random noise
"""
import json
import mailbox
import os
import sqlite3
import subprocess
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

WEBKIT_EPOCH_OFFSET = 11644473600
INTENSITY = [0.8, 1.0, 0.7, 1.0, 0.5, 0.15, 0.1]   # Monday .. Sunday
ME = "maya@example.org"
OTHER_DEV = "sam@example.org"

CHROME_SCHEMA = """
CREATE TABLE urls(id INTEGER PRIMARY KEY AUTOINCREMENT,url LONGVARCHAR,title LONGVARCHAR,visit_count INTEGER DEFAULT 0 NOT NULL,typed_count INTEGER DEFAULT 0 NOT NULL,last_visit_time INTEGER NOT NULL,hidden INTEGER DEFAULT 0 NOT NULL);
CREATE TABLE visits(id INTEGER PRIMARY KEY AUTOINCREMENT,url INTEGER NOT NULL,visit_time INTEGER NOT NULL,from_visit INTEGER,external_referrer_url TEXT,transition INTEGER DEFAULT 0 NOT NULL,segment_id INTEGER,visit_duration INTEGER DEFAULT 0 NOT NULL,incremented_omnibox_typed_score BOOLEAN DEFAULT FALSE NOT NULL,opener_visit INTEGER,originator_cache_guid TEXT,originator_visit_id INTEGER,originator_from_visit INTEGER,originator_opener_visit INTEGER,is_known_to_sync BOOLEAN DEFAULT FALSE NOT NULL,consider_for_ntp_most_visited BOOLEAN DEFAULT FALSE NOT NULL,visited_link_id INTEGER DEFAULT 0 NOT NULL,app_id TEXT);
CREATE INDEX visits_url_index ON visits (url);
CREATE INDEX visits_time_index ON visits (visit_time);
"""

WORK_SITES = [("github.com", .30), ("stackoverflow.com", .18), ("docs.python.org", .12), ("arxiv.org", .06),
              ("news.ycombinator.com", .10), ("youtube.com", .08), ("reddit.com", .08), ("wikipedia.org", .08)]
NIGHT_SITES = [("youtube.com", .45), ("reddit.com", .35), ("news.ycombinator.com", .20)]
LEISURE_SITES = [("reddit.com", .5), ("youtube.com", .5)]
SUBJECTS = ["Quarterly planning", "Question about the report", "Lunch on Friday?", "Draft for review", "Meeting notes",
            "Budget update", "Release checklist", "Intro: new teammate", "Follow-up", "Schedule change"]
BULK_FROM = ["newsletter@digest.example.com", "news@weekly.example.net", "noreply@shop.example.com"]
PEOPLE = ["lena@acme.example.com", "tobias@acme.example.com", "priya@partner.example.net", "jonas@uni.example.edu",
          "carla@startup.example.io", "omar@acme.example.com"]
FILES = [f"src/module_{i:02d}.py" for i in range(12)]


def _pick(rng, pairs):
    names = [p[0] for p in pairs]
    w = np.array([p[1] for p in pairs], dtype=float)
    return names[rng.choice(len(names), p=w / w.sum())]


def _local(day: date, hour_float: float, tz) -> datetime:
    """A local wall-clock moment on `day`; an hour past 24 rolls into the next day."""
    base = datetime(day.year, day.month, day.day)
    return (base + timedelta(hours=float(hour_float))).replace(tzinfo=tz)


def _clip_normal(rng, mean, sd, lo, hi):
    return float(np.clip(rng.normal(mean, sd), lo, hi))


def generate(out: Path, *, seed: int = 7, days: int = 140, start: date = date(2026, 1, 5), tz_name: str = "Europe/Berlin") -> dict:
    """Write the files into `out` (created/overwritten) and return, and save, the truth."""
    if start.weekday() != 0:
        raise ValueError("start must be a Monday")
    if days < 56:
        raise ValueError("days must be at least 56 (the planted patterns need room)")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tz = ZoneInfo(tz_name)
    rng = np.random.default_rng(seed)

    change_day = 7 * round(0.5 * days / 7)
    dip_start = 7 * round(0.64 * days / 7)
    anomaly_day = 7 * round(0.29 * days / 7) + 4          # a Friday
    vacation = (28, 29)                                    # Monday and Tuesday of week 5
    end_day = days

    visits, commits, mails, notes = [], [], [], []
    meetings: list[tuple[str, datetime, int, int]] = []  # (title, start, minutes, attendees) for single events

    in_dip = lambda d: dip_start <= d < dip_start + 7
    for d in range(days):
        day = start + timedelta(days=d)
        wd = day.weekday()
        scale = INTENSITY[wd] * (0.2 if in_dip(d) else 1.0)
        away = d in vacation

        # --- commits
        if d == anomaly_day or away:
            n_commits = 0
        else:
            mean = 3.0 * (1 + 0.65 * d / (days - 1)) * scale
            n_commits = int(rng.poisson(mean))
        for _ in range(n_commits):
            if wd in (1, 3) and rng.random() < 0.6:
                hour = _clip_normal(rng, 10.5, 0.8, 9.0, 11.99)
            elif wd < 5:
                hour = _clip_normal(rng, 14.0, 2.5, 9.0, 19.0)
            else:
                hour = _clip_normal(rng, 15.0, 2.5, 10.0, 20.0)
            commits.append((_local(day, hour, tz), "me"))

        # --- visits
        n_visits = int(rng.poisson(60 * scale * (0.2 if away else 1.0)))
        for _ in range(n_visits):
            hour = _clip_normal(rng, 13.0, 3.0, 8.0, 20.0) if wd < 5 else _clip_normal(rng, 15.0, 3.0, 9.0, 22.0)
            visits.append((_local(day, hour, tz), _pick(rng, WORK_SITES)))
        if d >= change_day and wd < 5 and not away:
            for _ in range(int(rng.poisson(25 * (0.2 if in_dip(d) else 1.0)))):
                visits.append((_local(day, 23.0 + rng.random() * 3.0, tz), _pick(rng, NIGHT_SITES)))
        if d == anomaly_day:
            for _ in range(int(rng.poisson(400))):
                visits.append((_local(day, 14.0 + rng.random() * 6.0, tz), _pick(rng, LEISURE_SITES)))

        # --- single meetings (the standup and the weekly 1:1 are repeating events, added below)
        if wd < 5 and not in_dip(d) and not away:
            n_extra = 3 if wd == 2 else int(rng.poisson(0.4))
            for _ in range(n_extra):
                st = _local(day, 10.0 + 0.5 * int(rng.integers(0, 14)), tz)
                meetings.append((f"Sync {d}-{len(meetings)}", st, int(rng.choice([30, 45, 60])), int(rng.integers(3, 9))))

        # --- mail (weekdays only)
        if wd < 5 and not away:
            for _ in range(int(rng.poisson(12 * scale))):
                mails.append(("recv", _local(day, _clip_normal(rng, 12.0, 3.0, 7.5, 20.0), tz)))
            for _ in range(int(rng.poisson(4 * scale))):
                mails.append(("sent", _local(day, _clip_normal(rng, 13.0, 3.0, 8.0, 20.0), tz)))

        # --- notes: a journal entry on some days; words per note is pure noise
        if rng.random() < (0.7 if wd < 5 else 0.3) and not in_dip(d):
            notes.append((day, int(max(20, rng.normal(250, 80)))))

    # ------------------------------------------------------------------ Chrome history
    chrome_dir = out / "chrome"
    chrome_dir.mkdir(exist_ok=True)
    hist = chrome_dir / "History"
    if hist.exists():
        hist.unlink()
    conn = sqlite3.connect(hist)
    conn.executescript(CHROME_SCHEMA)
    url_ids: dict[str, int] = {}
    visits.sort(key=lambda v: v[0])
    for dt, domain in visits:
        token = int(rng.integers(10**8, 10**9))
        url = f"https://www.{domain}/path/{token % 1000}?session=CANARY{token}&q=private-search"
        if url not in url_ids:
            cur = conn.execute("INSERT INTO urls (url, title, visit_count, last_visit_time) VALUES (?,?,?,?)",
                               (url, f"TITLE-CANARY {domain} {token % 1000}", 1, 0))
            url_ids[url] = cur.lastrowid
        micro = (int(dt.timestamp()) + WEBKIT_EPOCH_OFFSET) * 1_000_000
        dur = 0 if rng.random() < 0.15 else int(min(3600, rng.lognormal(np.log(40), 1.0))) * 1_000_000
        conn.execute("INSERT INTO visits (url, visit_time, transition, visit_duration) VALUES (?,?,?,?)",
                     (url_ids[url], micro, int(rng.choice([0, 1, 2, 8])) | 0x20000000, dur))
    n_internal = 0
    for u in ["chrome://settings/", "chrome://newtab/", "file:///Users/maya/secret/plan.html", "about:blank", "chrome-extension://abc/page.html"]:
        cur = conn.execute("INSERT INTO urls (url, title, visit_count, last_visit_time) VALUES (?,?,?,?)", (u, "internal", 1, 0))
        for k in range(3):
            micro = (int((datetime.combine(start, datetime.min.time()) + timedelta(hours=9 + k)).replace(tzinfo=tz).timestamp()) + WEBKIT_EPOCH_OFFSET) * 1_000_000
            conn.execute("INSERT INTO visits (url, visit_time, visit_duration) VALUES (?,?,0)", (cur.lastrowid, micro))
            n_internal += 1
    conn.commit()
    conn.close()

    # ------------------------------------------------------------------ git (fast-import writes a real repository)
    repo = out / "repo"
    if repo.exists():
        import shutil
        shutil.rmtree(repo)
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    all_commits = [(dt, "me") for dt, _ in commits]
    # a few commits by someone else, so the author filter has something to filter out
    for _ in range(25):
        d = int(rng.integers(0, days))
        all_commits.append((_local(start + timedelta(days=d), 10 + float(rng.random() * 6), tz), "other"))
    all_commits.sort(key=lambda c: c[0])
    content: dict[str, list[str]] = {}
    counter = 0
    stream = bytearray()
    changed_lines_me = 0
    n_me = 0
    for i, (dt, who) in enumerate(all_commits, 1):
        ts = int(dt.timestamp())
        off = dt.utcoffset()
        mins = int(off.total_seconds() // 60)
        tzs = f"{'+' if mins >= 0 else '-'}{abs(mins) // 60:02d}{abs(mins) % 60:02d}"
        ident = f"Maya <{ME}>" if who == "me" else f"Sam <{OTHER_DEV}>"
        msg = f"Change {i}: {['fix', 'add', 'refactor', 'tidy'][i % 4]} {FILES[i % len(FILES)]}".encode()
        files = [FILES[int(rng.integers(0, len(FILES)))]]
        if rng.random() < 0.1:
            files.append(FILES[int(rng.integers(0, len(FILES)))])
        files = sorted(set(files))
        stream += f"commit refs/heads/main\nauthor {ident} {ts} {tzs}\ncommitter {ident} {ts} {tzs}\ndata {len(msg)}\n".encode() + msg + b"\n"
        total = 0
        for f in files:
            lines = content.get(f, [])
            add = int(rng.integers(1, 15))
            rem = min(len(lines), int(rng.poisson(3)))
            kept = lines[: len(lines) - rem]
            new = []
            for _ in range(add):
                counter += 1
                new.append(f"line {counter}")
            content[f] = kept + new
            total += add + rem
            body = ("\n".join(content[f]) + "\n").encode()
            stream += f"M 100644 inline {f}\ndata {len(body)}\n".encode() + body + b"\n"
        if who == "me":
            changed_lines_me += total
            n_me += 1
    subprocess.run(["git", "-C", str(repo), "fast-import", "--quiet"], input=bytes(stream), check=True)

    # ------------------------------------------------------------------ calendar (.ics)
    def ics_dt(dt: datetime) -> str:
        return f"TZID={tz_name}:{dt.strftime('%Y%m%dT%H%M%S')}"

    last_day = start + timedelta(days=end_day - 1)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//synthetic persona//EN", "X-WR-CALNAME:Work"]
    def vevent(uid, summary, dtstart_line, dtend_line, extra=()):
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{summary}", dtstart_line, dtend_line, *extra,
                      "DESCRIPTION:DESCRIPTION-CANARY secret agenda", "LOCATION:LOCATION-CANARY Room 7",
                      "BEGIN:VALARM", "TRIGGER:-PT10M", "ACTION:DISPLAY", "DESCRIPTION:Reminder", "END:VALARM", "END:VEVENT"])

    standup_start = _local(start, 9.5, tz)
    excluded_days = [d for d in range(days) if (in_dip(d) or d in vacation) and (start + timedelta(days=d)).weekday() < 5]
    ex = ",".join(_local(start + timedelta(days=d), 9.5, tz).strftime("%Y%m%dT%H%M%S") for d in excluded_days)
    moved_day = 16       # a Wednesday; that day's standup moves to 10:00 (a RECURRENCE-ID override)
    moved_orig = _local(start + timedelta(days=moved_day), 9.5, tz)
    vevent("standup@synth", "Daily standup", f"DTSTART;{ics_dt(standup_start)}", f"DTEND;{ics_dt(standup_start + timedelta(minutes=15))}",
           [f"RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;UNTIL={last_day.strftime('%Y%m%d')}T235959Z",
            f"EXDATE;TZID={tz_name}:{ex}", "ATTENDEE:mailto:a@example.org", "ATTENDEE:mailto:b@example.org", "ATTENDEE:mailto:c@example.org"])
    new_standup = _local(start + timedelta(days=moved_day), 10.0, tz)
    vevent("standup@synth", "Daily standup", f"DTSTART;{ics_dt(new_standup)}", f"DTEND;{ics_dt(new_standup + timedelta(minutes=15))}",
           [f"RECURRENCE-ID;{ics_dt(moved_orig)}", "ATTENDEE:mailto:a@example.org", "ATTENDEE:mailto:b@example.org", "ATTENDEE:mailto:c@example.org"])
    first_wed = start + timedelta(days=2)
    one_start = _local(first_wed, 14.0, tz)
    ex_wed = ",".join(_local(start + timedelta(days=d), 14.0, tz).strftime("%Y%m%dT%H%M%S")
                      for d in range(days) if (start + timedelta(days=d)).weekday() == 2 and (in_dip(d) or d in vacation))
    one_rule = f"RRULE:FREQ=WEEKLY;BYDAY=WE;UNTIL={last_day.strftime('%Y%m%d')}T235959Z"
    vevent("oneonone@synth", "1:1 with manager", f"DTSTART;{ics_dt(one_start)}", f"DTEND;{ics_dt(one_start + timedelta(hours=1))}",
           [one_rule] + ([f"EXDATE;TZID={tz_name}:{ex_wed}"] if ex_wed else []) + ["ATTENDEE:mailto:boss@example.org"])
    for i, (title, st, minutes, attendees) in enumerate(meetings):
        vevent(f"single{i}@synth", title, f"DTSTART;{ics_dt(st)}", f"DTEND;{ics_dt(st + timedelta(minutes=minutes))}",
               [f"ATTENDEE:mailto:p{k}@example.org" for k in range(attendees)])
    holiday_days = [10, 66]
    for i, hd in enumerate(holiday_days):
        hdate = start + timedelta(days=hd)
        vevent(f"holiday{i}@synth", "Public holiday", f"DTSTART;VALUE=DATE:{hdate.strftime('%Y%m%d')}",
               f"DTEND;VALUE=DATE:{(hdate + timedelta(days=1)).strftime('%Y%m%d')}")
    utc_start = _local(start + timedelta(days=15), 15.0, tz).astimezone(ZoneInfo("UTC"))
    vevent("webinar@synth", "Webinar (UTC)", f"DTSTART:{utc_start.strftime('%Y%m%dT%H%M%SZ')}",
           f"DTEND:{(utc_start + timedelta(hours=1)).strftime('%Y%m%dT%H%M%SZ')}")
    ny = datetime(2026, 2, 3, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    vevent("nyc@synth", "Call with New York", f"DTSTART;TZID=America/New_York:{ny.strftime('%Y%m%dT%H%M%S')}",
           f"DTEND;TZID=America/New_York:{(ny + timedelta(minutes=30)).strftime('%Y%m%dT%H%M%S')}")
    lines.append("END:VCALENDAR")
    (out / "calendar.ics").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")

    # what the calendar should hold, counted from the plan and not from the parser
    weekdays_all = [d for d in range(days) if (start + timedelta(days=d)).weekday() < 5]
    excl = {d for d in range(days) if in_dip(d) or d in vacation}
    n_standups = len([d for d in weekdays_all if d not in excl])
    n_one = len([d for d in range(days) if (start + timedelta(days=d)).weekday() == 2 and d not in excl])
    n_meetings = n_standups + n_one + len(meetings) + 2    # + the UTC webinar and the New York call
    # the New York call (2026-02-03) and the webinar must fall inside the horizon the test reads with; they do (days >= 56)
    n_allday = len(holiday_days)

    # ------------------------------------------------------------------ notes
    notes_dir = out / "notes"
    if notes_dir.exists():
        import shutil
        shutil.rmtree(notes_dir)
    (notes_dir / "journal").mkdir(parents=True)
    (notes_dir / "projects").mkdir()
    (notes_dir / ".obsidian").mkdir()
    hidden = notes_dir / ".obsidian" / "workspace.md"
    hidden.write_text("# hidden app file\n" + "hidden word " * 10)
    os.utime(hidden, (_local(start, 8.0, tz).timestamp(),) * 2)       # set like every other file, so reruns are identical
    (notes_dir / "scratch.md").write_text("# Scratch\n\nSome loose thoughts, see [[Plan]].\n")
    os.utime(notes_dir / "scratch.md", (_local(start + timedelta(days=3), 18.0, tz).timestamp(),) * 2)
    for day, words in notes:
        text = f"# Journal {day.isoformat()}\n\n" + " ".join(["word"] * (words - 3)) + "\nNOTE-CANARY private thought\n"
        path = notes_dir / "journal" / f"{day.isoformat()}.md"
        path.write_text(text)
        stamp = _local(day, 21.5, tz).timestamp()
        os.utime(path, (stamp, stamp))
    for i, name in enumerate(["plan", "reading", "ideas", "budget", "travel", "recipes"]):
        path = notes_dir / "projects" / f"{name}.md"
        path.write_text(f"---\ntags: [x]\n---\n# {name.title()}\n\n" + " ".join(["idea"] * (40 + 20 * i)) + "\n")
        stamp = _local(start + timedelta(days=10 + 15 * i), 16.0, tz).timestamp()
        os.utime(path, (stamp, stamp))
    n_notes = len(notes) + 6 + 1

    # ------------------------------------------------------------------ mail (.mbox)
    box_path = out / "mail.mbox"
    if box_path.exists():
        box_path.unlink()
    box = mailbox.mbox(str(box_path))
    mails.sort(key=lambda m: m[1])
    recv_msgs = []
    sent_count = recv_count = 0
    reply_latencies = []
    serial = 0

    def new_msg(frm, to, subj, when, mid, refs=None, bulk=False):
        m = EmailMessage()
        m["From"], m["To"], m["Subject"], m["Date"] = frm, to, subj, format_datetime(when)
        m["Message-ID"] = f"<{mid}@synth>"
        if refs:
            m["In-Reply-To"] = f"<{refs[-1]}@synth>"
            m["References"] = " ".join(f"<{r}@synth>" for r in refs)
        if bulk:
            m["List-Unsubscribe"] = "<mailto:unsubscribe@example.com>"
        m.set_content("BODY-CANARY the private body of this message.")
        boxed = mailbox.mboxMessage(m)
        boxed.set_from("MAILER-DAEMON", time.gmtime(int(when.timestamp())))   # not the clock of the moment of writing: files must be reproducible
        return boxed

    for kind, when in mails:
        serial += 1
        if kind == "recv":
            bulk = rng.random() < 0.3
            frm = BULK_FROM[int(rng.integers(0, len(BULK_FROM)))] if bulk else PEOPLE[int(rng.integers(0, len(PEOPLE)))]
            subj = SUBJECTS[int(rng.integers(0, len(SUBJECTS)))]
            box.add(new_msg(frm, ME, subj, when, f"r{serial}", bulk=bulk))
            recv_count += 1
            if not bulk:
                recv_msgs.append((frm, subj, when, f"r{serial}"))
        else:
            to = PEOPLE[int(rng.integers(0, len(PEOPLE)))]
            box.add(new_msg(ME, to, SUBJECTS[int(rng.integers(0, len(SUBJECTS)))], when, f"s{serial}"))
            sent_count += 1
    # replies to a share of the received mail: their delay is random, with no structure (the planted non-pattern)
    for frm, subj, when, mid in recv_msgs:
        if rng.random() < 0.4:
            latency_min = float(rng.lognormal(np.log(90), 1.2))
            reply_when = when + timedelta(minutes=latency_min)
            serial += 1
            box.add(new_msg(ME, frm, "Re: " + subj, reply_when, f"x{serial}", refs=[mid]))
            sent_count += 1
            reply_latencies.append(latency_min)
    box.flush()
    box.close()

    # ------------------------------------------------------------------ the truth
    def local_hour(dt):
        return dt.hour + dt.minute / 60

    commit_times = [dt for dt, _ in commits]
    tuth = [c for c in commit_times if c.weekday() in (1, 3) and 9 <= local_hour(c) < 12]
    first4 = len([c for c in commit_times if (c.date() - start).days < 28])
    last4 = len([c for c in commit_times if (c.date() - start).days >= days - 28])
    week_visits = {}
    for dt, _ in visits:
        wk = (dt.date() - start).days // 7
        week_visits[wk] = week_visits.get(wk, 0) + 1
    weekday_visits = [(dt, dom) for dt, dom in visits if dt.weekday() < 5]
    def late_share(rows):
        return (sum(1 for dt, _ in rows if dt.hour >= 22 or dt.hour < 3) / len(rows)) if rows else 0.0
    before = [(dt, dom) for dt, dom in weekday_visits if (dt.date() - start).days < change_day]
    after = [(dt, dom) for dt, dom in weekday_visits if (dt.date() - start).days >= change_day]
    day_visits = {}
    for dt, _ in visits:
        day_visits[(dt.date() - start).days] = day_visits.get((dt.date() - start).days, 0) + 1
    counts_wo_anom = [v for k, v in day_visits.items() if k != anomaly_day]
    wed_minutes = []
    other_minutes = []
    for d in range(days):
        wd = (start + timedelta(days=d)).weekday()
        if wd >= 5 or d in excl:
            continue
        mins = 15 + (60 if wd == 2 else 0) + sum(m for _, st, m, _ in meetings if (st.date() - start).days == d)
        (wed_minutes if wd == 2 else other_minutes).append(mins)
    visits_http = len(visits)
    truth = {
        "seed": seed, "tz": tz_name, "start": start.isoformat(), "days": days, "me": [ME],
        "patterns": [
            {"id": "weekly_peak", "stream": "commit", "description": "commits cluster Tue/Thu 09:00-12:00",
             "share_in_window": round(len(tuth) / max(1, len(commit_times)), 4)},
            {"id": "trend_commits", "stream": "commit", "description": "expected daily commit rate rises from 3.0 to about 5.0 (full-intensity day)",
             "first_4_weeks": first4, "last_4_weeks": last4},
            {"id": "late_night_shift", "stream": "visit", "change_day": change_day,
             "weekday_share_after_22h_before": round(late_share(before), 4), "weekday_share_after_22h_after": round(late_share(after), 4)},
            {"id": "dip_week", "stream": "visit", "from_day": dip_start, "to_day": dip_start + 7, "factor": 0.2,
             "visits_in_dip_week": week_visits.get(dip_start // 7, 0),
             "mean_visits_other_weeks": round(float(np.mean([v for k, v in week_visits.items() if k != dip_start // 7])), 1)},
            {"id": "anomaly_day", "stream": "visit", "day": anomaly_day, "visits": day_visits.get(anomaly_day, 0),
             "commits_that_day": len([c for c in commit_times if (c.date() - start).days == anomaly_day]),
             "max_visits_any_other_day": max(counts_wo_anom)},
            {"id": "meeting_heavy_wednesday", "stream": "meeting", "mean_meeting_minutes_wednesday": round(float(np.mean(wed_minutes)), 1),
             "mean_meeting_minutes_other_weekdays": round(float(np.mean(other_minutes)), 1)},
        ],
        "known_events": [
            {"id": "vacation", "days": list(vacation), "note": "days off: no commits, mail or meetings, and few visits"},
        ],
        "null_streams": [
            {"id": "email_reply_latency", "stream": "email", "note": "lognormal, median 90 min, no weekly or trend structure",
             "n_replies": len(reply_latencies)},
            {"id": "note_words", "stream": "note", "note": "normal(250, 80) per journal note, no structure", "n_notes": len(notes)},
        ],
        "counts": {
            "chrome_visits": visits_http, "chrome_skipped": n_internal,
            "git_commits_me": n_me, "git_commits_all": len(all_commits), "git_changed_lines_me": changed_lines_me,
            "ics_meetings": n_meetings, "ics_allday": n_allday,
            "notes": n_notes, "mbox_sent": sent_count, "mbox_received": recv_count,
        },
    }
    (out / "truth.json").write_text(json.dumps(truth, indent=2))
    return truth
