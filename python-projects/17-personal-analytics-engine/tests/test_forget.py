import sqlite3
from pathlib import Path

import pytest

from src import cli
from src.connectors.chrome import ChromeHistory
from src.connectors.mbox import MailArchive
from src.connectors.notes import MarkdownNotes
from src.core.db import connect
from src.core.privacy import forget_all, forget_source
from src.services.ingest import import_source
from src.core.vault import Vault
from tests.test_privacy import everything_on_disk, load


def fill(synth, path, **kw):
    out, _ = synth
    load(out, path, **kw)


def counts(path):
    c = sqlite3.connect(path)
    r = (c.execute("SELECT COUNT(*) FROM sources").fetchone()[0], c.execute("SELECT COUNT(*) FROM events").fetchone()[0])
    c.close()
    return r


def test_forgetting_a_source_removes_it_and_leaves_the_others(db, tmp_path):
    from tests.test_ingest import Fake, ev
    import_source(db, Fake([ev(1), ev(2)], identity="/a"))
    import_source(db, Fake([ev(1), ev(2), ev(3)], identity="/b"))
    assert forget_source(db, 1) == 2
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 3
    assert [r[0] for r in db.execute("SELECT id FROM sources")] == [2]


def test_forgetting_an_unknown_source_changes_nothing(db):
    from tests.test_ingest import Fake, ev
    import_source(db, Fake([ev(1)]))
    assert forget_source(db, 99) == 0
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_forgotten_text_is_gone_from_the_file_not_just_unlinked(synth, tmp_path):
    path = tmp_path / "a.db"
    fill(synth, path, titles=True)
    before = everything_on_disk(path)
    assert b"TITLE-CANARY" in before and b"Quarterly planning" in before
    conn = connect(path)
    chrome_id = conn.execute("SELECT id FROM sources WHERE kind='chrome'").fetchone()[0]
    removed = forget_source(conn, chrome_id)
    conn.close()
    after = everything_on_disk(path)
    assert removed > 1000
    assert b"TITLE-CANARY" not in after
    assert b"Quarterly planning" in after                  # the mail subjects of another source are untouched
    assert len(after) < len(before)                        # the file shrank: freed pages were dropped


def test_the_scan_would_notice_text_left_behind(synth, tmp_path):
    """Control: an ordinary delete with the safety off leaves the bytes in the file."""
    path = tmp_path / "a.db"
    fill(synth, path, titles=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA secure_delete = OFF")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("DELETE FROM sources WHERE kind='chrome'")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    assert b"TITLE-CANARY" in everything_on_disk(path)


def test_forget_all_leaves_an_empty_database_and_no_text(synth, tmp_path):
    path = tmp_path / "a.db"
    fill(synth, path, titles=True)
    conn = connect(path)
    assert forget_all(conn)[0] == 5
    conn.close()
    assert counts(path) == (0, 0)
    data = everything_on_disk(path)
    assert b"TITLE-CANARY" not in data and b"Quarterly planning" not in data and b"Daily standup" not in data


def test_the_database_works_normally_after_forgetting(synth, tmp_path):
    path = tmp_path / "a.db"
    fill(synth, path)
    conn = connect(path)
    forget_all(conn)
    out, truth = synth
    r = import_source(conn, MarkdownNotes(out / "notes", tz="Europe/Berlin"))
    assert r.inserted == truth["counts"]["notes"]
    conn.close()


def test_forgetting_does_not_stop_the_same_files_being_imported_again(synth, tmp_path):
    """Documented behaviour: 'forget' removes what was read, it does not blacklist the file."""
    out, truth = synth
    path = tmp_path / "a.db"
    conn = connect(path)
    import_source(conn, MarkdownNotes(out / "notes"))
    forget_source(conn, 1)
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    assert import_source(conn, MarkdownNotes(out / "notes")).inserted == truth["counts"]["notes"]
    conn.close()


def test_forgetting_inside_an_encrypted_database_is_saved(synth, tmp_path):
    out, truth = synth
    path = tmp_path / "v.db"
    with Vault(path, "pw", n_log2=10) as v:
        import_source(v.conn, MarkdownNotes(out / "notes"))
        import_source(v.conn, MailArchive(out / "mail.mbox", me=["maya@example.org"]))
        forget_source(v.conn, 2)
    with Vault(path, "pw", n_log2=10) as v:
        assert v.conn.execute("SELECT COUNT(*) FROM events WHERE kind LIKE 'email%'").fetchone()[0] == 0
        assert v.conn.execute("SELECT COUNT(*) FROM events WHERE kind='note'").fetchone()[0] == truth["counts"]["notes"]


# ---------------------------------------------------------------- the command

@pytest.fixture
def loaded(synth, tmp_path):
    path = tmp_path / "a.db"
    fill(synth, path)
    return path


def run(path, *args):
    return cli.main(["--db", str(path), *args])


def test_forget_without_yes_only_says_what_would_go(loaded, capsys):
    before = counts(loaded)
    assert run(loaded, "forget", "1") == 0
    out = capsys.readouterr().out
    assert "would remove source #1 chrome" in out and "Add --yes" in out
    assert counts(loaded) == before
    assert run(loaded, "forget", "--all") == 0
    assert "would remove everything: 5 sources" in capsys.readouterr().out and counts(loaded) == before


def test_forget_with_yes_removes_one_source(loaded, capsys):
    assert run(loaded, "forget", "1", "--yes") == 0
    assert "removed source #1 chrome" in capsys.readouterr().out
    assert counts(loaded)[0] == 4


def test_forget_all_with_yes(loaded, capsys):
    assert run(loaded, "forget", "--all", "--yes") == 0
    assert counts(loaded) == (0, 0)


@pytest.mark.parametrize("args", [["forget"], ["forget", "1", "--all"], ["forget", "99"]])
def test_forget_needs_a_clear_target(loaded, args, capsys):
    before = counts(loaded)
    assert run(loaded, *args, "--yes") == 1
    assert "error:" in capsys.readouterr().err and counts(loaded) == before
