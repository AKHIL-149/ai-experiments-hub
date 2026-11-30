"""The local SQLite store: one table of events from every source, and one table saying where they came from."""
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    path_hash TEXT NOT NULL,
    options TEXT NOT NULL DEFAULT '{}',
    first_imported_at INTEGER NOT NULL,
    last_imported_at INTEGER NOT NULL,
    UNIQUE (kind, path_hash)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    ext_id TEXT NOT NULL,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER,
    tz_offset_min INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    category TEXT,
    value REAL,
    meta TEXT NOT NULL DEFAULT '{}',
    UNIQUE (source_id, ext_id),
    CHECK (end_ts IS NULL OR end_ts >= start_ts)
);
CREATE INDEX IF NOT EXISTS events_time ON events (start_ts);
CREATE INDEX IF NOT EXISTS events_kind_time ON events (kind, start_ts);
"""


def connect(path) -> sqlite3.Connection:
    """Open (and if needed create) the database. ':' paths such as ':memory:' are used as they are."""
    p = str(path)
    if p != ":memory:":
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    found = conn.execute("PRAGMA user_version").fetchone()[0]
    if found > SCHEMA_VERSION:
        conn.close()
        raise RuntimeError(f"database has schema version {found}, this program knows up to {SCHEMA_VERSION}")
    if p != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    return conn
