import sqlite3
from pathlib import Path

import pytest

from src.core.db import SCHEMA_VERSION, connect


def _source(conn, kind="notes", h="a"):
    return conn.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES (?,?,?,0,0)", (kind, "x", h)).lastrowid


def _event(conn, sid, ext="1", start=1000, end=None):
    conn.execute("INSERT INTO events (source_id, ext_id, kind, start_ts, end_ts) VALUES (?,?,?,?,?)", (sid, ext, "note", start, end))


def test_tables_and_version(db):
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sources", "events"} <= names
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_reopening_keeps_data_and_does_not_recreate(tmp_path):
    p = tmp_path / "a.db"
    c = connect(p)
    _event(c, _source(c))
    c.commit()
    c.close()
    c2 = connect(p)
    assert c2.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    assert c2.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    c2.close()


def test_forgetting_a_source_removes_its_events(db):
    a, b = _source(db, h="a"), _source(db, h="b")
    _event(db, a)
    _event(db, a, ext="2")
    _event(db, b)
    db.execute("DELETE FROM sources WHERE id = ?", (a,))
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_one_event_per_id_within_a_source_but_not_across(db):
    a, b = _source(db, h="a"), _source(db, h="b")
    _event(db, a)
    _event(db, b)               # same ext_id in another source is fine
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, a)


def test_same_path_cannot_be_two_sources_of_one_kind(db):
    _source(db, "notes", "h")
    _source(db, "git", "h")     # another kind is fine
    with pytest.raises(sqlite3.IntegrityError):
        _source(db, "notes", "h")


def test_event_cannot_end_before_it_starts(db):
    s = _source(db)
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, s, start=100, end=99)


def test_event_needs_an_existing_source(db):
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, 999)


def test_refuses_a_database_from_the_future(tmp_path):
    p = tmp_path / "f.db"
    c = sqlite3.connect(p)
    c.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    c.commit()
    c.close()
    with pytest.raises(RuntimeError):
        connect(p)


def test_a_new_database_file_and_its_new_folder_are_private(tmp_path):
    import os
    import stat
    p = tmp_path / "fresh" / "a.db"
    c = connect(p)
    _event(c, _source(c))
    c.commit()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600 and stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    wal = Path(str(p) + "-wal")
    assert wal.exists() and stat.S_IMODE(wal.stat().st_mode) == 0o600
    c.close()


def test_an_existing_folder_and_file_keep_their_permissions(tmp_path):
    import os
    import stat
    tmp_path.chmod(0o755)
    p = tmp_path / "a.db"
    connect(p).close()
    os.chmod(p, 0o640)
    connect(p).close()
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o755 and stat.S_IMODE(p.stat().st_mode) == 0o640


def test_deleted_content_is_overwritten_by_default(db):
    assert db.execute("PRAGMA secure_delete").fetchone()[0] == 1
