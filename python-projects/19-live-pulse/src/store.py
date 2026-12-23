"""Counts per minute in PostgreSQL. No post or title text is stored: only how much arrived, how it sounded, and how many
mentioned each topic word.

Each batch is saved in one transaction together with the position it was read up to, so stopping the program
at any moment neither loses a batch nor counts one twice.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

import psycopg2
from psycopg2.extras import execute_values

from . import config, trends, words

SCHEMA = """
CREATE TABLE IF NOT EXISTS minute_counts (
    source text NOT NULL, minute timestamptz NOT NULL, lang text NOT NULL, events integer NOT NULL,
    PRIMARY KEY (source, minute, lang));
CREATE TABLE IF NOT EXISTS coverage (
    source text NOT NULL, minute timestamptz NOT NULL, seconds integer NOT NULL,
    PRIMARY KEY (source, minute));
CREATE TABLE IF NOT EXISTS minute_mood (
    source text NOT NULL, minute timestamptz NOT NULL, scored integer NOT NULL, total double precision NOT NULL,
    positive integer NOT NULL, negative integer NOT NULL, PRIMARY KEY (source, minute));
CREATE TABLE IF NOT EXISTS topic_counts (
    source text NOT NULL, minute timestamptz NOT NULL, term text NOT NULL, people integer NOT NULL,
    scored integer NOT NULL, total double precision NOT NULL, positive integer NOT NULL, negative integer NOT NULL,
    PRIMARY KEY (source, minute, term));
CREATE INDEX IF NOT EXISTS topic_counts_minute ON topic_counts (minute);
CREATE INDEX IF NOT EXISTS topic_counts_term ON topic_counts (term, minute);
CREATE TABLE IF NOT EXISTS topic_minutes (source text NOT NULL, minute timestamptz NOT NULL, PRIMARY KEY (source, minute));
CREATE TABLE IF NOT EXISTS positions (stream text PRIMARY KEY, last_id text NOT NULL);
"""


KEEP_DAYS = 7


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


def moods(entries: list[tuple[str, dict]]) -> dict[tuple, list]:
    """(source, minute) -> [scored, total, positive, negative] over the messages that can be judged."""
    out: dict[tuple, list] = {}
    for _, f in entries:
        try:
            if f["k"] != "e":
                continue
            score = words.mood(f["s"], f["l"], f["x"])
            if score is None:
                continue
            row = out.setdefault((f["s"], minute_of(float(f["t"]))), [0, 0.0, 0, 0])
        except (KeyError, ValueError, OverflowError, OSError):
            continue
        row[0] += 1
        row[1] += score
        row[2] += score >= words.POSITIVE
        row[3] += score <= words.NEGATIVE
    return out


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
        feelings = moods(entries)
        with self.db, self.db.cursor() as cur:           # one transaction: the counts and the position together
            if counts:
                execute_values(cur, "INSERT INTO minute_counts (source, minute, lang, events) VALUES %s "
                                    "ON CONFLICT (source, minute, lang) DO UPDATE SET events = minute_counts.events + EXCLUDED.events",
                               [(*key, n) for key, n in counts.items()])
            if beats:
                execute_values(cur, "INSERT INTO coverage (source, minute, seconds) VALUES %s "
                                    "ON CONFLICT (source, minute) DO UPDATE SET seconds = LEAST(60, coverage.seconds + EXCLUDED.seconds)",
                               [(*key, min(60, n)) for key, n in beats.items()])
            if feelings:
                execute_values(cur, "INSERT INTO minute_mood (source, minute, scored, total, positive, negative) VALUES %s "
                                    "ON CONFLICT (source, minute) DO UPDATE SET scored = minute_mood.scored + EXCLUDED.scored, "
                                    "total = minute_mood.total + EXCLUDED.total, positive = minute_mood.positive + EXCLUDED.positive, "
                                    "negative = minute_mood.negative + EXCLUDED.negative",
                               [(*key, *row) for key, row in feelings.items()])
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

    # ---- topics ----------------------------------------------------------------------------------------------------

    def save_topics(self, done: list[tuple[str, float]], rows: list[tuple]) -> None:
        if not done:
            return
        with self.db, self.db.cursor() as cur:
            execute_values(cur, "INSERT INTO topic_minutes (source, minute) VALUES %s ON CONFLICT DO NOTHING",
                           [(s, minute_of(m)) for s, m in done])
            if rows:
                execute_values(cur, "INSERT INTO topic_counts (source, minute, term, people, scored, total, positive, negative) VALUES %s "
                                    "ON CONFLICT (source, minute, term) DO UPDATE SET people = topic_counts.people + EXCLUDED.people, "
                                    "scored = topic_counts.scored + EXCLUDED.scored, total = topic_counts.total + EXCLUDED.total, "
                                    "positive = topic_counts.positive + EXCLUDED.positive, negative = topic_counts.negative + EXCLUDED.negative",
                               [(s, minute_of(m), term[:100], *rest) for s, m, term, *rest in rows], page_size=1000)

    def forget(self, now: float) -> None:
        with self.db, self.db.cursor() as cur:
            for table in ("topic_counts", "topic_minutes"):
                cur.execute(f"DELETE FROM {table} WHERE minute < %s", (minute_of(now - KEEP_DAYS * 86400),))

    def _spans(self, cur, now: float, window: int) -> tuple[datetime, datetime]:
        return minute_of(now - trends.BASELINE_H * 3600), minute_of(now - (window + 2) * 60)

    def covered(self, cur, start: datetime, edge: datetime) -> dict[str, tuple[float, float]]:
        """source -> (minutes listened to since `edge`, and before it), counting only minutes whose topics were saved."""
        cur.execute("""
            SELECT t.source, COALESCE(SUM(c.seconds) FILTER (WHERE t.minute >= %(edge)s), 0) / 60.0,
                             COALESCE(SUM(c.seconds) FILTER (WHERE t.minute < %(edge)s), 0) / 60.0
            FROM topic_minutes t JOIN coverage c ON c.source = t.source AND c.minute = t.minute
            WHERE t.minute >= %(start)s GROUP BY t.source""", {"start": start, "edge": edge})
        return {s: (float(a), float(b)) for s, a, b in cur.fetchall()}

    def trending(self, now: float, window: int = trends.WINDOW_MIN, limit: int = 15):
        """(trends, {source: (minutes now, minutes before)})."""
        with self.db, self.db.cursor() as cur:
            start, edge = self._spans(cur, now, window)
            covered = self.covered(cur, start, edge)
            cur.execute("""
                SELECT source, term, SUM(people) FILTER (WHERE minute >= %(edge)s),
                       COALESCE(SUM(people) FILTER (WHERE minute < %(edge)s), 0),
                       COALESCE(SUM(scored) FILTER (WHERE minute >= %(edge)s), 0),
                       COALESCE(SUM(total) FILTER (WHERE minute >= %(edge)s), 0)
                FROM topic_counts WHERE minute >= %(start)s GROUP BY source, term
                HAVING SUM(people) FILTER (WHERE minute >= %(edge)s) >= 1""", {"start": start, "edge": edge})
            rows = [(s, term, int(n), int(b), int(sc), float(t)) for s, term, n, b, sc, t in cur.fetchall()]
        return trends.rank(rows, covered, limit), covered

    def topic(self, term: str, minutes: int = 60):
        """(minute, source, people, scored, total) for one topic, oldest first."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT minute, source, people, scored, total FROM topic_counts "
                        "WHERE term = %s AND minute > now() - make_interval(mins => %s) ORDER BY minute, source",
                        (" ".join(term.lower().split()), minutes))
            return cur.fetchall()
