"""Writes evaluation/grouping_2026-12-30_evening.csv: how alerts were grouped in a second three-hour recording.

It was made after the same-headline rule was added, to test that rule on news it was not designed from. No two
stories had the same headlines, so the rule never applied. What the table does show is the joining by posts.

As before, the verdicts are the judgement of the assistant that helped build this, from samples of the posts, and
only the alert's word is stored.
"""
import csv
from pathlib import Path

import psycopg2

# Joins that were not plainly right: word@time -> verdict
ADVERTS = "wrong: one advertiser joined to weather reports"
MATCHDAY = "mixed: several different football matches chained into one entry"
NOT_RIGHT = {f"{w}@16:20": ADVERTS for w in ("estimate", "depot", "request", "timing")} | {"separate@16:21": ADVERTS}
NOT_RIGHT |= {"attacking@14:17": "doubtful", "mexico@16:24": "doubtful", "falling@14:04": "doubtful", "wed@14:32": "doubtful"}
MATCHDAY_ENTRY = "aston@13:04"

# Alerts that began a new entry although they were about something already shown: word@time -> what it was
MISSED = {
    "raya@14:14": "Fulham v Arsenal", "counter@14:14": "Fulham v Arsenal",
    "lfc@15:12": "Aston Villa v Liverpool", "mings@16:21": "Aston Villa v Liverpool", "reds@16:22": "Aston Villa v Liverpool",
    "maguire@13:56": "Manchester United v Sunderland", "bruno@13:58": "Manchester United v Sunderland",
    "mufc@15:27": "Manchester United v Sunderland", "caicedo@15:27": "Ipswich v Chelsea", "cuba@15:42": "the strikes on Cuba",
}


def main() -> None:
    cur = psycopg2.connect(dbname="live_pulse").cursor()
    cur.execute("SELECT a.id, h.id, to_char(a.opened, 'HH24:MI'), a.kind, a.term, h.term || '@' || to_char(h.opened, 'HH24:MI') "
                "FROM alerts a JOIN alerts h ON h.id = COALESCE(a.happening, a.id) "
                "WHERE a.opened >= '2026-12-30 13:45' AND a.opened < '2026-12-30 17:00' ORDER BY a.opened, a.id")
    rows, seen = [], set()
    for ident, head, at, kind, term, under in cur.fetchall():
        me = f"{term}@{at}"
        if ident == head:
            verdict = "new entry"
        elif under == MATCHDAY_ENTRY:
            verdict = MATCHDAY
        else:
            verdict = NOT_RIGHT.get(me, "rightly joined")
        why = "" if me in seen else MISSED.get(me, "")          # two alerts can share a word and a minute
        seen.add(me)
        rows.append([at, kind, term, under, verdict, why])
    missing = (set(NOT_RIGHT) | set(MISSED)) - seen
    assert not missing, f"no such alerts: {missing}"
    with open(Path(__file__).with_name("grouping_2026-12-30_evening.csv"), "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["time", "kind", "word", "shown under", "verdict", "already shown as"])
        out.writerows(rows)
    joined = [r for r in rows if r[4] != "new entry"]
    print(f"{len(rows)} alerts, {len({r[3] for r in rows})} entries, {len(joined)} joined")
    for verdict in sorted({r[4] for r in joined}):
        print(f"  {sum(r[4] == verdict for r in joined):>3}  {verdict}")
    print(f"  {sum(bool(r[5]) for r in rows)} entries or alerts that repeated something already shown")


if __name__ == "__main__":
    main()
