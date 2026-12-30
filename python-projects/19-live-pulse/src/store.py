"""Counts per minute in PostgreSQL. No post or title text is stored: only how much arrived, how it sounded, and how many
mentioned each topic word.

Each batch is saved in one transaction together with the position it was read up to, so stopping the program
at any moment neither loses a batch nor counts one twice.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

import psycopg2
from psycopg2.extras import Json, execute_values

from . import alerts, config, grouping, stories, topics, trends, words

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
CREATE TABLE IF NOT EXISTS watches (term text PRIMARY KEY, at_least integer NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (
    id serial PRIMARY KEY, key text NOT NULL, kind text NOT NULL, term text NOT NULL, detail jsonb NOT NULL,
    opened timestamptz NOT NULL, last_seen timestamptz NOT NULL, closed timestamptz, peak double precision NOT NULL,
    note text NOT NULL DEFAULT '');
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS happening integer;      -- the alert it was joined to; NULL: its own
CREATE INDEX IF NOT EXISTS alerts_key ON alerts (key, id);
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

    def covered(self, cur, start: datetime, edge: datetime, end: datetime | None = None) -> dict[str, tuple[float, float]]:
        """source -> (minutes listened to since `edge`, and before it), counting only minutes whose topics were saved."""
        cur.execute("""
            SELECT t.source, COALESCE(SUM(c.seconds) FILTER (WHERE t.minute >= %(edge)s), 0) / 60.0,
                             COALESCE(SUM(c.seconds) FILTER (WHERE t.minute < %(edge)s), 0) / 60.0
            FROM topic_minutes t JOIN coverage c ON c.source = t.source AND c.minute = t.minute
            WHERE t.minute >= %(start)s AND (%(end)s::timestamptz IS NULL OR t.minute < %(end)s)
            GROUP BY t.source""", {"start": start, "edge": edge, "end": end})
        return {s: (float(a), float(b)) for s, a, b in cur.fetchall()}

    def trending(self, now: float, window: int = trends.WINDOW_MIN, limit: int = 15):
        """(trends, {source: (minutes now, minutes before)})."""
        with self.db, self.db.cursor() as cur:
            start, edge = self._spans(cur, now, window)
            end = minute_of(now + 60)                                    # for a past `now`, nothing that came after it
            covered = self.covered(cur, start, edge, end)
            cur.execute("""
                SELECT source, term, SUM(people) FILTER (WHERE minute >= %(edge)s),
                       COALESCE(SUM(people) FILTER (WHERE minute < %(edge)s), 0),
                       COALESCE(SUM(scored) FILTER (WHERE minute >= %(edge)s), 0),
                       COALESCE(SUM(total) FILTER (WHERE minute >= %(edge)s), 0)
                FROM topic_counts WHERE minute >= %(start)s AND minute < %(end)s GROUP BY source, term
                HAVING SUM(people) FILTER (WHERE minute >= %(edge)s) >= 1""", {"start": start, "edge": edge, "end": end})
            rows = [(s, term, int(n), int(b), int(sc), float(t)) for s, term, n, b, sc, t in cur.fetchall()]
        return trends.rank(rows, covered, limit), covered

    def topic(self, term: str, minutes: int = 60):
        """(minute, source, people, scored, total) for one topic, oldest first."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT minute, source, people, scored, total FROM topic_counts "
                        "WHERE term = %s AND minute > now() - make_interval(mins => %s) ORDER BY minute, source",
                        (" ".join(term.lower().split()), minutes))
            return cur.fetchall()

    # ---- watches and alerts ----------------------------------------------------------------------------------------

    def watches(self) -> dict[str, int]:
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT term, at_least FROM watches ORDER BY term")
            return dict(cur.fetchall())

    def watch(self, term: str, at_least: int | None) -> bool:
        """Set a watch, or remove it with None. False if there was nothing to remove."""
        term = " ".join(term.lower().split())[:100]
        with self.db, self.db.cursor() as cur:
            if at_least is None:
                cur.execute("DELETE FROM watches WHERE term = %s", (term,))
                return cur.rowcount > 0
            cur.execute("INSERT INTO watches VALUES (%s, %s) ON CONFLICT (term) DO UPDATE SET at_least = EXCLUDED.at_least",
                        (term, max(1, at_least)))
        return True

    def topic_rows(self, cur, start: datetime, edge: datetime, end: datetime, terms: list[str] | None = None) -> list[alerts.TopicRow]:
        """Every topic mentioned between edge and end, with what it did from start to edge."""
        cur.execute("""
            SELECT source, term,
                   COALESCE(SUM(people) FILTER (WHERE minute >= %(edge)s), 0), COALESCE(SUM(people) FILTER (WHERE minute < %(edge)s), 0),
                   COUNT(*) FILTER (WHERE minute >= %(edge)s), COALESCE(MAX(people) FILTER (WHERE minute >= %(edge)s), 0),
                   COALESCE(SUM(scored) FILTER (WHERE minute >= %(edge)s), 0), COALESCE(SUM(total) FILTER (WHERE minute >= %(edge)s), 0),
                   COALESCE(SUM(scored) FILTER (WHERE minute < %(edge)s), 0), COALESCE(SUM(total) FILTER (WHERE minute < %(edge)s), 0)
            FROM topic_counts
            WHERE minute >= %(start)s AND minute < %(end)s
              AND (source, term) IN (SELECT source, term FROM topic_counts WHERE minute >= %(edge)s AND minute < %(end)s
                                     AND (%(terms)s::text[] IS NULL OR term = ANY(%(terms)s::text[])))
            GROUP BY source, term""", {"start": start, "edge": edge, "end": end, "terms": terms})
        return [alerts.TopicRow(r[0], r[1], int(r[2]), int(r[3]), int(r[4]), int(r[5]), int(r[6]), float(r[7]), int(r[8]), float(r[9]))
                for r in cur.fetchall()]

    def candidates(self, now: float) -> list[alerts.Candidate]:
        """What deserves an alert at `now`, looking only at minutes that are over and saved."""
        end = minute_of(now - 60)                       # the minute before this one may still be settling
        edge = minute_of(now - 60 - alerts.WINDOW_MIN * 60)
        ten = minute_of(now - 60 - 600)
        start = minute_of(now - trends.BASELINE_H * 3600)
        wanted = self.watches()
        with self.db, self.db.cursor() as cur:
            covered = self.covered(cur, start, edge, end)
            rows = self.topic_rows(cur, start, edge, end)
            found = alerts.spikes(rows, covered) + alerts.mood_turns(rows)
            if wanted:
                found += alerts.watches(self.topic_rows(cur, start, ten, end, list(wanted)), wanted)
            for source in alerts.VOLUME_SOURCES:
                cur.execute("""
                    SELECT c.minute >= %(edge)s, COALESCE(SUM(m.events), 0) * 60.0 / c.seconds
                    FROM coverage c LEFT JOIN minute_counts m ON m.source = c.source AND m.minute = c.minute
                    WHERE c.source = %(source)s AND c.seconds >= 55 AND c.minute >= %(start)s AND c.minute < %(end)s
                    GROUP BY c.minute, c.seconds""", {"source": source, "start": start, "edge": edge, "end": end})
                values = cur.fetchall()
                c = alerts.volume(source, [float(v) for is_now, v in values if is_now], [float(v) for is_now, v in values if not is_now])
                if c:
                    found.append(c)
        return found

    def story_candidates(self, now: float) -> list[alerts.Candidate]:
        """Subjects present in more than one source just now, from minutes that are over and saved."""
        end = minute_of(now - 60)
        near = minute_of(now - 60 - stories.NEAR_MIN * 60)
        news = minute_of(now - 60 - stories.NEWS_MIN * 60)
        start = minute_of(now - trends.BASELINE_H * 3600)
        with self.db, self.db.cursor() as cur:
            covered = self.covered(cur, start, near, end)
            cur.execute("""
                WITH t AS (SELECT source, term, minute, people,
                                  CASE WHEN source = 'news' THEN %(news)s ELSE %(near)s END AS edge
                           FROM topic_counts WHERE minute >= %(start)s AND minute < %(end)s),
                     shared AS (SELECT term FROM t WHERE minute >= edge GROUP BY term HAVING COUNT(DISTINCT source) > 1)
                SELECT source, term, COALESCE(SUM(people) FILTER (WHERE minute >= edge), 0),
                       COALESCE(SUM(people) FILTER (WHERE minute < edge), 0),
                       extract(epoch FROM MIN(minute) FILTER (WHERE minute >= edge))
                FROM t JOIN shared USING (term) GROUP BY source, term""", {"start": start, "end": end, "near": near, "news": news})
            mentions = [stories.Mention(s, t, int(n), int(b), float(f or 0)) for s, t, n, b, f in cur.fetchall()]
        return stories.find(mentions, covered)

    def series(self, source: str, now: float, days: int = KEEP_DAYS) -> list[float]:
        """Events a minute from the first minute recorded up to the last finished one, NaN where nothing listened."""
        end = minute_of(now - 60)
        with self.db, self.db.cursor() as cur:
            cur.execute("""
                SELECT extract(epoch FROM c.minute), COALESCE(SUM(m.events), 0) * 60.0 / c.seconds
                FROM coverage c LEFT JOIN minute_counts m ON m.source = c.source AND m.minute = c.minute
                WHERE c.source = %s AND c.seconds >= 55 AND c.minute >= %s AND c.minute < %s
                GROUP BY c.minute, c.seconds ORDER BY c.minute""", (source, minute_of(now - days * 86400), end))
            rows = [(float(t), float(v)) for t, v in cur.fetchall()]
        if not rows:
            return []
        values = [float("nan")] * int((end.timestamp() - rows[0][0]) // 60)
        for t, v in rows:
            values[int((t - rows[0][0]) // 60)] = v
        return values

    # ---- for the dashboard -----------------------------------------------------------------------------------------

    def minutes(self, at: float, span: int) -> dict[str, list[list]]:
        """source -> one [epoch, events or null, seconds listened] for each of the `span` minutes up to `at`."""
        last = minute_of(at).timestamp()
        first = last - (span - 1) * 60
        with self.db, self.db.cursor() as cur:
            cur.execute("""
                SELECT c.source, extract(epoch FROM c.minute), c.seconds, COALESCE(SUM(m.events), 0)
                FROM coverage c LEFT JOIN minute_counts m ON m.source = c.source AND m.minute = c.minute
                WHERE c.minute >= %s AND c.minute <= %s GROUP BY c.source, c.minute, c.seconds""",
                        (minute_of(first), minute_of(last)))
            seen = {(source, float(t)): (int(n), int(sec)) for source, t, sec, n in cur.fetchall()}
        out: dict[str, list[list]] = {}
        for source in sorted({s for s, _ in seen}):
            out[source] = [[first + i * 60, *seen.get((source, first + i * 60), (None, 0))] for i in range(span)]
        return out

    def last_marks(self, at: float) -> dict[str, float]:
        """source -> the end of the last stretch it was heard delivering, no later than `at`."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT DISTINCT ON (source) source, extract(epoch FROM minute), seconds FROM coverage "
                        "WHERE minute <= %s AND minute > %s ORDER BY source, minute DESC", (minute_of(at), minute_of(at - 86400)))
            return {source: min(at, float(t) + sec) for source, t, sec in cur.fetchall()}

    def stretches(self, gap_min: int = 5, days: int = KEEP_DAYS) -> list[list[float]]:
        """[from, to] of each unbroken run of full minutes, oldest first: what there is to replay."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT DISTINCT extract(epoch FROM minute) FROM coverage WHERE seconds >= 55 AND source IN ('wikipedia', 'bluesky') "
                        "AND minute > now() - make_interval(days => %s) ORDER BY 1", (days,))
            out: list[list[float]] = []
            for (value,) in cur.fetchall():
                t = float(value)
                if out and t - out[-1][1] <= gap_min * 60:
                    out[-1][1] = t + 60
                else:
                    out.append([t, t + 60])
        return out

    def alerts_at(self, at: float, hours: int = 24, limit: int = 100) -> list[tuple]:
        """As alert_list, as of `at`: (opened epoch, closed epoch or None if still open then, kind, term, detail, note)."""
        stamp = datetime.fromtimestamp(at, tz=timezone.utc)
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT extract(epoch FROM opened), CASE WHEN closed <= %(at)s THEN extract(epoch FROM closed) END, "
                        "kind, term, detail || jsonb_build_object('happening', COALESCE(happening, id)), note FROM alerts WHERE opened <= %(at)s AND opened > %(at)s - make_interval(hours => %(hours)s) "
                        "ORDER BY opened DESC, peak DESC LIMIT %(limit)s", {"at": stamp, "hours": hours, "limit": limit})
            return [(float(o), None if c is None else float(c), k, t, d, n) for o, c, k, t, d, n in cur.fetchall()]

    def topic_series(self, term: str, at: float, span: int) -> list[list]:
        """[epoch, source, mentions, mood or null] for one topic in the `span` minutes up to `at`."""
        last = minute_of(at).timestamp()
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT extract(epoch FROM minute), source, people, scored, total FROM topic_counts "
                        "WHERE term = %s AND minute >= %s AND minute <= %s ORDER BY minute, source",
                        (term, minute_of(last - (span - 1) * 60), minute_of(last)))
            return [[float(t), source, people, round(total / scored, 2) if scored else None] for t, source, people, scored, total in cur.fetchall()]

    def heard(self, at: float, span: int) -> dict[str, list[float]]:
        """source -> the minutes in the `span` up to `at` that were fully heard and whose topics have had time to be saved."""
        last = minute_of(at).timestamp()
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT source, extract(epoch FROM minute) FROM coverage WHERE seconds >= 55 AND minute >= %s AND minute <= %s ORDER BY 1, 2",
                        (minute_of(last - (span - 1) * 60), minute_of(at - topics.SETTLE_S)))
            out: dict[str, list[float]] = {}
            for source, t in cur.fetchall():
                out.setdefault(source, []).append(float(t))
        return out

    def raise_alerts(self, now: float, found: list[alerts.Candidate]) -> list[tuple[int, alerts.Candidate]]:
        """Record what was found. Returns only the alerts that are new."""
        stamp = datetime.fromtimestamp(now, tz=timezone.utc)
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT DISTINCT ON (key) id, key, extract(epoch FROM last_seen), extract(epoch FROM closed), peak "
                        "FROM alerts ORDER BY key, id DESC")
            known = [alerts.Open(i, k, float(seen), None if closed is None else float(closed), peak) for i, k, seen, closed, peak in cur.fetchall()]
            new, refresh, close = alerts.reconcile(known, found, now)
            for ident, c, peak in refresh:
                cur.execute("UPDATE alerts SET key = %s, term = %s, last_seen = %s, detail = %s, peak = %s WHERE id = %s",
                            (c.key, c.term, stamp, Json(c.detail), peak, ident))
            if close:
                cur.execute("UPDATE alerts SET closed = %s WHERE id = ANY(%s)", (stamp, close))
            opened = []
            for c in new:
                cur.execute("INSERT INTO alerts (key, kind, term, detail, opened, last_seen, peak) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                            (c.key, c.kind, c.term, Json(c.detail), stamp, stamp, c.score))
                opened.append((cur.fetchone()[0], c))
        return opened

    def joinable(self, now: float, not_these: list[int]) -> list[tuple[int, str, int]]:
        """(id, word, happening) of the alerts that a new one may be about the same thing as."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT id, term, COALESCE(happening, id) FROM alerts WHERE kind = ANY(%s) AND id <> ALL(%s) "
                        "AND (closed IS NULL OR last_seen > %s) ORDER BY id",
                        (list(grouping.KINDS), not_these, datetime.fromtimestamp(now - grouping.RECENT_S, tz=timezone.utc)))
            return cur.fetchall()

    def told(self, now: float, not_these: list[int]) -> list[tuple[int, int, list[str]]]:
        """(id, happening, headlines) of the stories that a new one may be the same news as, oldest first."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT id, COALESCE(happening, id), detail->'headlines' FROM alerts WHERE kind = 'story' "
                        "AND id <> ALL(%s) AND (closed IS NULL OR last_seen > %s) ORDER BY id",
                        (not_these, datetime.fromtimestamp(now - grouping.SAME_NEWS_S, tz=timezone.utc)))
            return [(ident, happening, headlines or []) for ident, happening, headlines in cur.fetchall()]

    def terms(self, ids: list[int]) -> dict[int, str]:
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT id, term FROM alerts WHERE id = ANY(%s)", (ids,))
            return dict(cur.fetchall())

    def join(self, happenings: dict[int, int]) -> None:
        """id -> the happening it belongs to."""
        with self.db, self.db.cursor() as cur:
            for ident, happening in happenings.items():
                cur.execute("UPDATE alerts SET happening = %s WHERE id = %s", (happening, ident))

    def set_note(self, ident: int, note: str) -> None:
        with self.db, self.db.cursor() as cur:
            cur.execute("UPDATE alerts SET note = %s WHERE id = %s", (note, ident))

    def alert_list(self, hours: int = 24, limit: int = 100, kind: str | None = None):
        """(opened, closed, kind, term, detail, note), newest first."""
        with self.db, self.db.cursor() as cur:
            cur.execute("SELECT opened, closed, kind, term, detail || jsonb_build_object('happening', COALESCE(happening, id)), note FROM alerts WHERE opened > now() - make_interval(hours => %s) "
                        "AND (%s::text IS NULL OR kind = %s) ORDER BY opened DESC, peak DESC LIMIT %s", (hours, kind, kind, limit))
            return cur.fetchall()
