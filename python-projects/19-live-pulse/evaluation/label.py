"""Writes evaluation/alerts_2026-12-29.csv: every alert from one recording, with a verdict on each.

The verdicts are one person's-eye judgement made by the assistant that helped build this, not a measurement
by independent raters. Only the alert's word is stored, never a post.
"""
import csv
from pathlib import Path

import psycopg2

# verdict: real = a thing that happened; routine = true but expected (weather bots, weekly shows, the calendar);
# noise = an ordinary word, nothing happened; unclear = could not be told.
VERDICTS = {
    "real": {
        "NBA trade": ["draymond", "anthony davis", "warriors", "wizards", "traded", "draymond green", "anthony", "nba", "moses moody", "steph", "davis"],
        "senator's committee seats": ["fetterman", "relations", "committee@13:41", "schumer"],
        "UN Security Council on Cuba": ["un security council"],
        "Tottenham v Brighton": ["spurs", "brighton", "whistle"],
        "Hull v Leeds": ["leeds", "hull"],
    },
    "routine": {"": ["area forecast discussion", "afd", "cst", "advisory", "new year's", "iembot additional details", "mph", "beyondthegates", "thearchers"]},
    "noise": {"": ["tool", "tue", "und", "lower", "centre", "international", "unusual", "cozy", "kitchen", "request", "timing", "estimate", "separate", "falling"]},
    "unclear": {"": ["bookstore", "memq", "gamedev", "homeland", "committee@12:30", "developing", "trading", "cinema", "ukrainian", "esme"]},
}
POSTS_FROM = "13:17"        # the post text behind earlier alerts was already gone when they were judged


def main() -> None:
    lookup = {name: (verdict, happening) for verdict, groups in VERDICTS.items() for happening, names in groups.items() for name in names}
    db = psycopg2.connect(dbname="live_pulse")
    cur = db.cursor()
    cur.execute("SELECT to_char(opened, 'HH24:MI'), kind, term FROM alerts WHERE opened >= '2026-12-29 11:00' AND opened < '2026-12-29 14:30' ORDER BY opened, term")
    rows = []
    for at, kind, term in cur.fetchall():
        verdict, happening = lookup.get(f"{term}@{at}") or lookup[term]          # a new word fails here rather than pass unjudged
        basis = "headline" if kind == "story" else "posts read" if at >= POSTS_FROM else "the word and the alerts around it"
        rows.append([at, kind, term, verdict, happening, basis])
    with open(Path(__file__).with_name("alerts_2026-12-29.csv"), "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["time", "kind", "word", "verdict", "happening", "judged from"])
        out.writerows(rows)
    total = len(rows)
    for verdict in VERDICTS:
        n = sum(r[3] == verdict for r in rows)
        print(f"{verdict:<8} {n:>3}  {n / total:.0%}")
    print(f"total    {total:>3}")
    for kind in ("spike", "mood", "story"):
        of = [r for r in rows if r[1] == kind]
        print(f"{kind}: {sum(r[3] == 'real' for r in of)} real of {len(of)}")
    for happening in VERDICTS["real"]:
        print(f"  {sum(r[4] == happening for r in rows):>2} alerts: {happening}")


if __name__ == "__main__":
    main()
