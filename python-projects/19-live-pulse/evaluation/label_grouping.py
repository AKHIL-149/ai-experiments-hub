"""Writes evaluation/grouping_2026-12-30.csv: how repeated alerts were grouped in one three-hour recording.

One row for each alert, with the entry it was shown in and a verdict on that grouping. As in label.py the verdicts
are the judgement of the assistant that helped build this, not of independent raters, and no post is stored.

The computer restarted after the recording and the private copy of the posts was lost. Samples of every group had
been read before that; of single alerts, only those from about 12:10 on could be checked against posts.
"""
import csv
from pathlib import Path

import psycopg2

# What each entry of more than one alert turned out to be, by the word of its first alert (word@time).
GROUPS = {
    "milked@10:17": "a happening", "issued@10:48": "a happening", "residents@11:05": "a happening",
    "louisville@11:16": "a happening", "zach@11:32": "a happening", "cubans@11:52": "a happening", "coal@13:09": "a happening",
    "indiegame@11:02": "routine or adverts", "mph@11:03": "routine or adverts", "wed@11:09": "routine or adverts",
    "timely@11:24": "routine or adverts", "timing@13:07": "routine or adverts", "separate@13:07": "routine or adverts",
}
DOUBTFUL = {"falling@12:03": "an ordinary word joined to weather reports", "wed@11:09": "a weekday name heading weather bulletins"}
# Entries that should have been part of an earlier one: (word@time, the earlier one, why it was not).
MISSED = {
    "coal@13:09": ("residents@11:05", "more than an hour after the earlier one ended"),
    "kyiv@12:06": ("kyiv@10:43", "more than an hour after the earlier one ended"),
    "snapchat@12:28": ("snapchat@10:47", "more than an hour after the earlier one ended"),
    "aston@13:04": ("liverpool@11:37", "more than an hour after the earlier one ended"),
    "slur@11:57": ("meta@10:22", "same headline; too few shared posts, or not checkable"),
    "agrees@12:34": ("snapchat@12:28", "same headline; 4 shared posts where 5 are needed"),
    "highlight@12:18": ("draws@11:10", "same headline; no shared posts"),
    "separate@13:07": ("timing@13:07", "one advertiser; no shared posts"),
}


def main() -> None:
    db = psycopg2.connect(dbname="live_pulse")
    cur = db.cursor()
    cur.execute("SELECT id, COALESCE(happening, id), to_char(opened, 'HH24:MI'), kind, term FROM alerts "
                "WHERE opened >= '2026-12-30 10:10' AND opened < '2026-12-30 13:15' ORDER BY opened, id")
    alerts = cur.fetchall()
    name = {ident: f"{term}@{at}" for ident, _, at, _, term in alerts}
    missing = (set(GROUPS) | set(DOUBTFUL) | set(MISSED)) - set(name.values())
    assert not missing, f"no such alerts: {missing}"
    size = {}
    for _, happening, *_ in alerts:
        size[happening] = size.get(happening, 0) + 1
    rows = []
    for ident, happening, at, kind, term in alerts:
        me, first = name[ident], name[happening]
        verdict = "alone" if size[happening] == 1 else "first of its entry" if ident == happening else "rightly joined"
        if me in DOUBTFUL:
            verdict = "doubtful"
        about = GROUPS[first] if size[happening] > 1 else ""
        other, why = MISSED.get(me, ("", ""))
        rows.append([at, kind, term, first, verdict, about, other, why])
    with open(Path(__file__).with_name("grouping_2026-12-30.csv"), "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["time", "kind", "word", "shown under", "verdict", "the entry is", "should be with", "why it was not"])
        out.writerows(rows)
    joined = [r for r in rows if size_of(r, rows) > 1 and f"{r[2]}@{r[0]}" != r[3]]
    print(f"{len(rows)} alerts, {len(size)} entries, {len(joined)} joined to an earlier alert")
    for verdict in ("rightly joined", "doubtful"):
        print(f"  {verdict}: {sum(r[4] == verdict for r in joined)}")
    for about in ("a happening", "routine or adverts"):
        print(f"  right, about {about}: {sum(r[4] == 'rightly joined' and r[5] == about for r in joined)}")
    print(f"entries that should have been part of another: {len(MISSED)}")


def size_of(row: list, rows: list) -> int:
    return sum(r[3] == row[3] for r in rows)


if __name__ == "__main__":
    main()
