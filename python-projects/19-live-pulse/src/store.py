"""Counts per minute in PostgreSQL. No post or title text is stored, only how much arrived.

Each batch is saved in one transaction together with the position it was read up to, so stopping the program
at any moment neither loses a batch nor counts one twice.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

import psycopg2
from psycopg2.extras import execute_values

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS minute_counts (
    source text NOT NULL, minute timestamptz NOT NULL, lang text NOT NULL, events integer NOT NULL,
    PRIMARY KEY (source, minute, lang));
CREATE TABLE IF NOT EXISTS coverage (
    source text NOT NULL, minute timestamptz NOT NULL, seconds integer NOT NULL,
    PRIMARY KEY (source, minute));
CREATE TABLE IF NOT EXISTS positions (stream text PRIMARY KEY, last_id text NOT NULL);
"""


def minute_of(ts: float) -> datetime:
    return datetime.fromtimestamp(ts - ts % 60, tz=timezone.utc)


def tally(entries: list[tuple[str, dict]]) -> tuple[Counter, Counter]:
    """(events per source, minute and language; seconds covered per source and minute). Bad entries are skipped."""
    counts, beats = Counter(), Counter()
    for _, f in entries:
        try:
            minute = minute_of(float(f["t"]))
            if f["k"] == "e":
                counts[(f["s"], minute, f["l"].replace("\x00", "")[:8])] += 1
            elif f["k"] == "b":
                beats[(f["s"], minute)] += 1
        except (KeyError, ValueError, OverflowError, OSError):
            continue
    return counts, beats


class Store:
    def __init__(self, dsn: str = config.DATABASE_URL) -> None:
        self.db = psycopg2.connect(dsn)
        with self.db, self.db.cursor() as cur:
            cur.execute(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def position(self, stream: str) -> str:
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT last_id FROM positions WHERE stream = %s", (stream,))
            row = cur.fetchone()
        return row[0] if row else "0-0"

    def save(self, stream: str, entries: list[tuple[str, dict]]) -> None:
        if not entries:
            return
        counts, beats = tally(entries)
        with self.db, self.db.cursor() as cur:           # one transaction: the counts and the position together
            if counts:
                execute_values(cur, "INSERT INTO minute_counts (source, minute, lang, events) VALUES %s "
                                    "ON CONFLICT (source, minute, lang) DO UPDATE SET events = minute_counts.events + EXCLUDED.events",
                               [(*key, n) for key, n in counts.items()])
            if beats:
                execute_values(cur, "INSERT INTO coverage (source, minute, seconds) VALUES %s "
                                    "ON CONFLICT (source, minute) DO UPDATE SET seconds = LEAST(60, coverage.seconds + EXCLUDED.seconds)",
                               [(*key, min(60, n)) for key, n in beats.items()])
            cur.execute("INSERT INTO positions (stream, last_id) VALUES (%s, %s) "
                        "ON CONFLICT (stream) DO UPDATE SET last_id = EXCLUDED.last_id", (stream, entries[-1][0]))

    def recent(self, minutes: int = 10) -> list[tuple[datetime, str, int, int]]:
        """(minute, source, events, seconds covered), newest first."""
        with self.db, self.db.cursor() as cur:
            cur.execute("""
                SELECT c.minute, c.source, COALESCE(SUM(m.events), 0)::int, c.seconds
                FROM coverage c LEFT JOIN minute_counts m ON m.source = c.source AND m.minute = c.minute
                WHERE c.minute > now() - make_interval(mins => %s)
                GROUP BY c.minute, c.source, c.seconds ORDER BY c.minute DESC, c.source""", (minutes,))
            return cur.fetchall()
