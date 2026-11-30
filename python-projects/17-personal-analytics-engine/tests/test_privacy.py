"""Canaries: the synthetic person's files are salted with marker strings in every place a real life would hold
something private (URL query strings, page titles, email bodies, note text, calendar descriptions and
locations, addresses). If any marker can be found anywhere in the database file after an import with the
default settings, a connector is keeping something it promised not to.
"""
import re
import sqlite3

import pytest

from src.connectors.chrome import ChromeHistory
from src.connectors.git import GitHistory
from src.connectors.ics import IcsCalendar
from src.connectors.mbox import MailArchive
from src.connectors.notes import MarkdownNotes
from src.core.db import connect
from src.services.ingest import import_source

FAR = 4_000_000_000
CANARIES = [b"CANARY", b"private-search", b"session=", b"/path/", b"secret", b"agenda", b"Room 7", b"hidden word",
            b"private thought", b"private body", b"mailto"]
ME = "maya@example.org"


def load(out, db_path, *, titles=False, subjects=True, author=ME):
    conn = connect(db_path)
    import_source(conn, ChromeHistory(out / "chrome" / "History", keep_titles=titles, tz="Europe/Berlin"))
    import_source(conn, GitHistory(out / "repo", author=author, keep_subjects=subjects))
    import_source(conn, IcsCalendar(out / "calendar.ics", keep_titles=titles or subjects, tz="Europe/Berlin", horizon=FAR))
    import_source(conn, MarkdownNotes(out / "notes", keep_titles=titles or subjects, tz="Europe/Berlin"))
    import_source(conn, MailArchive(out / "mail.mbox", me=[ME], keep_subjects=subjects))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()


def everything_on_disk(db_path) -> bytes:
    data = b""
    for suffix in ("", "-wal", "-shm", "-journal"):
        p = type(db_path)(str(db_path) + suffix)
        if p.exists():
            data += p.read_bytes()
    return data


@pytest.fixture(scope="module")
def default_db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("priv") / "a.db"
    load(out, path)
    return path


@pytest.mark.parametrize("canary", CANARIES, ids=[c.decode() for c in CANARIES])
def test_no_private_marker_reaches_the_database_file(default_db, canary):
    assert canary not in everything_on_disk(default_db)


ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")


def all_text_values(db_path) -> str:
    """Every text value in every table, as one string (raw page bytes hold lookalike '@' byte patterns, values do not)."""
    conn = sqlite3.connect(db_path)
    out = []
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in conn.execute(f"SELECT * FROM {table}"):
            out.extend(v for v in row if isinstance(v, str))
    conn.close()
    return "\n".join(out)


def test_no_email_address_is_stored_in_any_value(default_db):
    assert ADDRESS.search(all_text_values(default_db)) is None


def test_the_address_scan_would_notice_an_address(tmp_path):
    conn = connect(tmp_path / "e.db")
    conn.execute("INSERT INTO sources (kind,label,path_hash,options,first_imported_at,last_imported_at) VALUES ('notes','y','h2',?,0,0)", ('{"me":"maya@example.org"}',))
    conn.commit()
    conn.close()
    assert ADDRESS.search(all_text_values(tmp_path / "e.db"))


def test_the_scan_can_actually_fail(synth, tmp_path):
    """Control: with titles switched on, the title marker IS in the file - so the scan above would notice a leak."""
    out, _ = synth
    path = tmp_path / "t.db"
    load(out, path, titles=True)
    assert b"TITLE-CANARY" in everything_on_disk(path)


def test_the_scan_can_fail_for_every_other_channel_too(synth, tmp_path):
    """Control for the connectors that have no switch for the marker: a connector that stored the text would be caught."""
    out, _ = synth
    conn = connect(tmp_path / "c.db")
    conn.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES ('notes','x','h',0,0)")
    conn.execute("INSERT INTO events (source_id, ext_id, kind, start_ts, meta) VALUES (1,'1','note',1000,?)", ('{"body":"NOTE-CANARY"}',))
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    assert b"CANARY" in everything_on_disk(tmp_path / "c.db")


def test_default_settings_keep_urls_to_a_bare_domain(default_db):
    conn = sqlite3.connect(default_db)
    cats = {r[0] for r in conn.execute("SELECT DISTINCT category FROM events WHERE kind='visit'")}
    assert cats <= {"github.com", "stackoverflow.com", "docs.python.org", "arxiv.org", "news.ycombinator.com", "youtube.com", "reddit.com", "wikipedia.org"}
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind='visit' AND title IS NOT NULL").fetchone()[0] == 0


def test_email_keeps_only_domains(default_db):
    conn = sqlite3.connect(default_db)
    cats = {r[0] for r in conn.execute("SELECT DISTINCT category FROM events WHERE kind LIKE 'email%'")}
    assert all("@" not in c and "." in c for c in cats)


def test_the_hidden_notes_folder_was_not_read(default_db):
    conn = sqlite3.connect(default_db)
    assert conn.execute("SELECT COUNT(*) FROM events WHERE ext_id LIKE '.obsidian%'").fetchone()[0] == 0


def test_sources_hold_a_hash_of_where_they_came_from_not_the_path(default_db):
    conn = sqlite3.connect(default_db)
    for (h,) in conn.execute("SELECT path_hash FROM sources"):
        assert len(h) == 40 and "/" not in h


def test_forgetting_a_source_leaves_no_trace_of_its_events(default_db, tmp_path):
    import shutil
    copy = tmp_path / "copy.db"
    shutil.copy(default_db, copy)
    conn = connect(copy)
    conn.execute("DELETE FROM sources WHERE kind = 'mbox'")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind LIKE 'email%'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 0
    conn.close()
