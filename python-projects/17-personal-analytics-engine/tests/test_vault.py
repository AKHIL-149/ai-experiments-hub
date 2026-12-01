import os
import sqlite3
import stat
from pathlib import Path

import pytest

from src import cli
from src.core import vault as vault_module
from src.core.db import connect
from src.core.vault import HEADER_LEN, MAGIC, PREFIX_LEN, Vault, VaultError, WrongPassphrase, is_encrypted
from tests.test_privacy import everything_on_disk

LOW = 10      # the minimum key-stretching cost: tests must not each spend a tenth of a second


def make(path, pw="pw", rows=3):
    with Vault(path, pw, n_log2=LOW) as v:
        v.conn.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES ('notes','TITLE-CANARY label','h',0,0)")
        for i in range(rows):
            v.conn.execute("INSERT INTO events (source_id, ext_id, kind, start_ts, title) VALUES (1,?,?,?,?)", (str(i), "note", 1000 + i, "SECRET-NOTE-TITLE"))
        v.conn.commit()


def test_round_trip(tmp_path):
    p = tmp_path / "v.db"
    make(p, rows=5)
    with Vault(p, "pw") as v:
        assert v.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 5
        assert v.conn.execute("SELECT title FROM events WHERE ext_id='0'").fetchone()[0] == "SECRET-NOTE-TITLE"


def test_nothing_readable_is_in_the_file(tmp_path):
    p = tmp_path / "v.db"
    make(p)
    raw = p.read_bytes()
    for marker in (b"SECRET-NOTE-TITLE", b"TITLE-CANARY", b"SQLite format", b"CREATE TABLE", b"events", b"sources"):
        assert marker not in raw
    assert raw.startswith(MAGIC) and is_encrypted(p)
    assert sorted(x.name for x in tmp_path.iterdir()) == ["v.db"]        # no plain copy, no -wal, no leftover temp file


def test_wrong_passphrase_is_refused_and_changes_nothing(tmp_path):
    p = tmp_path / "v.db"
    make(p)
    before = p.read_bytes()
    for bad in ("PW", "pw ", "other", "pw\u0000"):
        with pytest.raises(WrongPassphrase):
            Vault(p, bad)
    assert p.read_bytes() == before


def test_unicode_passphrases(tmp_path):
    p = tmp_path / "v.db"
    make(p, "pässwörd ☃ 日本")
    with Vault(p, "pässwörd ☃ 日本") as v:
        assert v.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 3
    with pytest.raises(WrongPassphrase):
        Vault(p, "passwörd ☃ 日本")


def test_an_empty_passphrase_is_refused(tmp_path):
    with pytest.raises(VaultError, match="empty passphrase"):
        Vault(tmp_path / "v.db", "")
    assert not (tmp_path / "v.db").exists()


def test_every_save_gives_different_bytes_for_the_same_data(tmp_path):
    p = tmp_path / "v.db"
    make(p)
    first = p.read_bytes()
    with Vault(p, "pw") as v:
        pass
    second = p.read_bytes()
    assert first != second and len(first) == len(second)
    assert first[PREFIX_LEN:HEADER_LEN] != second[PREFIX_LEN:HEADER_LEN]       # a fresh nonce each time
    assert first[:PREFIX_LEN] == second[:PREFIX_LEN]                           # the salt and settings stay


def test_two_files_with_the_same_passphrase_have_different_salts(tmp_path):
    make(tmp_path / "a.db")
    make(tmp_path / "b.db")
    assert (tmp_path / "a.db").read_bytes()[PREFIX_LEN - 16:PREFIX_LEN] != (tmp_path / "b.db").read_bytes()[PREFIX_LEN - 16:PREFIX_LEN]


@pytest.mark.parametrize("where", ["setting", "salt", "nonce", "ciphertext", "tag"])
def test_any_change_to_the_file_is_detected(tmp_path, where):
    p = tmp_path / "v.db"
    make(p)
    raw = bytearray(p.read_bytes())
    index = {"setting": len(MAGIC), "salt": len(MAGIC) + 3 + 2, "nonce": PREFIX_LEN + 3, "ciphertext": HEADER_LEN + 40, "tag": len(raw) - 1}[where]
    raw[index] ^= 0x01
    p.write_bytes(bytes(raw))
    with pytest.raises(VaultError):          # a changed setting byte may be refused earlier as unsupported; the rest as "wrong passphrase or damaged"
        Vault(p, "pw")


def test_damaged_and_foreign_files_are_clear_errors(tmp_path):
    p = tmp_path / "v.db"
    make(p)
    good = p.read_bytes()
    for name, content in (("short", good[:20]), ("cut", good[:HEADER_LEN + 8]), ("junk", b"not a database at all" * 20), ("empty", b"")):
        f = tmp_path / name
        f.write_bytes(content)
        with pytest.raises(VaultError):
            Vault(f, "pw")
    plain = tmp_path / "plain.db"
    connect(plain).close()
    with pytest.raises(VaultError, match="not an encrypted"):
        Vault(plain, "pw")


def test_a_hostile_file_cannot_demand_enormous_work(tmp_path):
    p = tmp_path / "v.db"
    make(p)
    raw = bytearray(p.read_bytes())
    raw[len(MAGIC)] = 40                      # key stretching of 2**40: refused before any is attempted
    p.write_bytes(bytes(raw))
    with pytest.raises(VaultError, match="unsupported"):
        Vault(p, "pw")
    raw[len(MAGIC)], raw[len(MAGIC) + 1] = LOW, 200
    p.write_bytes(bytes(raw))
    with pytest.raises(VaultError, match="unsupported"):
        Vault(p, "pw")


def test_only_sensible_settings_for_a_new_file(tmp_path):
    with pytest.raises(VaultError):
        Vault(tmp_path / "x.db", "pw", n_log2=4)
    with pytest.raises(VaultError):
        Vault(tmp_path / "y.db", "pw", n_log2=40)
    assert not list(tmp_path.iterdir())


def test_the_default_settings_are_recorded_in_the_file(tmp_path):
    p = tmp_path / "v.db"
    Vault(p, "pw").close()
    assert p.read_bytes()[len(MAGIC):len(MAGIC) + 3] == bytes([15, 8, 1])


def test_file_and_new_folder_are_private(tmp_path):
    p = tmp_path / "newdir" / "v.db"
    make(p)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700


def test_a_failed_save_leaves_the_old_file_whole_and_no_litter(tmp_path, monkeypatch):
    p = tmp_path / "v.db"
    make(p, rows=2)
    before = p.read_bytes()
    v = Vault(p, "pw")
    v.conn.execute("INSERT INTO events (source_id, ext_id, kind, start_ts) VALUES (1,'new','note',5000)")
    v.conn.commit()
    monkeypatch.setattr(vault_module.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        v.save()
    monkeypatch.undo()
    assert p.read_bytes() == before and sorted(x.name for x in tmp_path.iterdir()) == ["v.db"]
    v.conn.close()
    with Vault(p, "pw") as again:
        assert again.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


def test_unfinished_work_is_not_sealed_into_the_file(tmp_path):
    p = tmp_path / "v.db"
    make(p, rows=2)
    v = Vault(p, "pw")
    v.conn.execute("INSERT INTO events (source_id, ext_id, kind, start_ts) VALUES (1,'half','note',5000)")      # never committed
    with pytest.raises(VaultError, match="commit or roll back"):
        v.save()
    v.close()
    with Vault(p, "pw") as again:
        assert again.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


def test_closing_twice_and_using_after_close(tmp_path):
    v = Vault(tmp_path / "v.db", "pw", n_log2=LOW)
    v.close()
    v.close()
    with pytest.raises(VaultError, match="closed"):
        v.save()
    with pytest.raises(VaultError, match="closed"):
        v.load_plain(b"")


def test_is_encrypted(tmp_path):
    plain = tmp_path / "p.db"
    connect(plain).close()
    make(tmp_path / "v.db")
    assert is_encrypted(tmp_path / "v.db") and not is_encrypted(plain) and not is_encrypted(tmp_path / "missing")


def test_an_image_from_a_write_ahead_log_database_can_be_loaded(tmp_path):
    p = tmp_path / "plain.db"
    c = connect(p)                                    # connect() puts file databases in write-ahead-log mode
    c.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES ('notes','x','h',0,0)")
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    image = c.serialize()
    c.close()
    assert image[18] == image[19] == 2
    with Vault(tmp_path / "v.db", "pw", n_log2=LOW) as v:
        v.load_plain(image)
        assert v.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1


def test_a_bad_image_leaves_the_old_contents_usable(tmp_path):
    with Vault(tmp_path / "v.db", "pw", n_log2=LOW) as v:
        v.conn.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES ('notes','x','h',0,0)")
        v.conn.commit()
        with pytest.raises(sqlite3.DatabaseError):
            v.load_plain(b"this is not an sqlite image" * 100)
        assert v.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1


# ---------------------------------------------------------------- the command line

PASS_ENV = "PA_TEST_PASSPHRASE"


@pytest.fixture
def plain_db(tmp_path, synth):
    from tests.test_privacy import load
    out, _ = synth
    path = tmp_path / "a.db"
    load(out, path, titles=True)
    return path


def run(path, *args, env_value="correct horse", monkeypatch=None, use_env=True):
    argv = ["--db", str(path)]
    if use_env:
        argv += ["--passphrase-env", PASS_ENV]
    return cli.main(argv + list(args))


def count_events(path):
    c = sqlite3.connect(path)
    n = c.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    c.close()
    return n


def test_encrypting_an_existing_database(plain_db, monkeypatch, capsys):
    n = count_events(plain_db)
    assert n > 1000
    assert b"TITLE-CANARY" in everything_on_disk(plain_db)
    monkeypatch.setenv(PASS_ENV, "correct horse")
    assert run(plain_db, "encrypt") == 0
    assert f"sealed {plain_db} ({n} events)" in capsys.readouterr().out
    assert is_encrypted(plain_db)
    on_disk = everything_on_disk(plain_db)
    assert b"TITLE-CANARY" not in on_disk and b"SQLite format" not in on_disk and b"Quarterly planning" not in on_disk
    assert sorted(x.name for x in plain_db.parent.iterdir()) == ["a.db"]       # no -wal, -shm or staging file left
    assert run(plain_db, "sources") == 0
    assert "chrome" in capsys.readouterr().out
    with Vault(plain_db, "correct horse") as v:
        assert v.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == n


def test_an_encrypted_database_needs_the_passphrase(plain_db, monkeypatch, capsys):
    monkeypatch.setenv(PASS_ENV, "correct horse")
    run(plain_db, "encrypt")
    capsys.readouterr()
    assert run(plain_db, "sources", use_env=False) == 1
    assert "this database is encrypted" in capsys.readouterr().err
    monkeypatch.setenv(PASS_ENV, "wrong one")
    assert run(plain_db, "sources") == 1
    assert "wrong passphrase" in capsys.readouterr().err
    monkeypatch.delenv(PASS_ENV)
    assert run(plain_db, "sources") == 1
    assert "is not set or empty" in capsys.readouterr().err


def test_changes_to_an_encrypted_database_persist(plain_db, synth, monkeypatch, capsys):
    out, truth = synth
    monkeypatch.setenv(PASS_ENV, "correct horse")
    run(plain_db, "encrypt")
    n = count_events_encrypted(plain_db)
    assert run(plain_db, "forget", "1", "--yes") == 0
    assert count_events_encrypted(plain_db) == n - truth["counts"]["chrome_visits"]
    assert run(plain_db, "import", "chrome", str(out / "chrome" / "History")) == 0
    assert count_events_encrypted(plain_db) == n


def count_events_encrypted(path):
    with Vault(path, "correct horse") as v:
        return v.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def test_a_passphrase_for_an_unencrypted_database_is_refused(plain_db, monkeypatch, capsys):
    monkeypatch.setenv(PASS_ENV, "correct horse")
    assert run(plain_db, "sources") == 1
    assert "not encrypted: run 'encrypt' first" in capsys.readouterr().err


def test_encrypt_refuses_what_it_cannot_do(tmp_path, plain_db, monkeypatch, capsys):
    assert run(plain_db, "encrypt", use_env=False) == 1                       # no passphrase given
    assert "give the passphrase" in capsys.readouterr().err
    monkeypatch.setenv(PASS_ENV, "correct horse")
    assert run(tmp_path / "nope.db", "encrypt") == 1
    assert "no such database" in capsys.readouterr().err
    assert run(plain_db, "encrypt") == 0
    capsys.readouterr()
    assert run(plain_db, "encrypt") == 1
    assert "already encrypted" in capsys.readouterr().err


def test_a_new_database_can_be_created_encrypted_from_the_start(tmp_path, synth, monkeypatch):
    out, truth = synth
    monkeypatch.setenv(PASS_ENV, "correct horse")
    path = tmp_path / "new.db"
    assert run(path, "import", "notes", str(out / "notes")) == 0
    assert is_encrypted(path) and count_events_encrypted(path) == truth["counts"]["notes"]


def test_asking_for_the_passphrase_twice_when_sealing(plain_db, monkeypatch, capsys):
    answers = iter(["abc", "abd"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    assert cli.main(["--db", str(plain_db), "--ask-passphrase", "encrypt"]) == 1
    assert "the two passphrases differ" in capsys.readouterr().err
    assert not is_encrypted(plain_db)
    answers = iter(["abc", "abc"])
    assert cli.main(["--db", str(plain_db), "--ask-passphrase", "encrypt"]) == 0
    assert is_encrypted(plain_db)


def test_a_sealed_copy_that_does_not_match_is_never_put_in_place(plain_db, monkeypatch, capsys):
    before = count_events(plain_db)
    real = Vault.load_plain
    empty_image = connect(":memory:").serialize()
    monkeypatch.setattr(Vault, "load_plain", lambda self, data: real(self, empty_image))      # a sealing step that loses everything
    monkeypatch.setenv(PASS_ENV, "correct horse")
    assert run(plain_db, "encrypt") == 1
    assert "does not match the original: nothing was changed" in capsys.readouterr().err
    assert not is_encrypted(plain_db) and count_events(plain_db) == before         # still the readable original, still whole
    assert not (plain_db.parent / "a.db.sealing").exists()


def test_encrypt_says_so_when_the_file_is_not_a_database(tmp_path, monkeypatch, capsys):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"this is not a database" * 50)
    monkeypatch.setenv(PASS_ENV, "correct horse")
    assert run(junk, "encrypt") == 1
    assert "cannot read" in capsys.readouterr().err and junk.read_bytes() == b"this is not a database" * 50


def test_loading_an_image_closes_the_connection_it_replaces(tmp_path):
    with Vault(tmp_path / "v.db", "pw", n_log2=LOW) as v:
        old = v.conn
        v.load_plain(connect(":memory:").serialize())
        assert v.conn is not old
        with pytest.raises(sqlite3.ProgrammingError):
            old.execute("SELECT 1")


def test_leftover_write_ahead_files_of_the_old_database_are_removed(plain_db, monkeypatch):
    holder = sqlite3.connect(plain_db)                   # another program still has the database open, so its -wal / -shm stay on disk
    holder.execute("SELECT COUNT(*) FROM events").fetchone()
    assert Path(str(plain_db) + "-wal").exists() and Path(str(plain_db) + "-shm").exists()
    monkeypatch.setenv(PASS_ENV, "correct horse")
    assert run(plain_db, "encrypt") == 0
    holder.close()
    assert sorted(x.name for x in plain_db.parent.iterdir()) == ["a.db"]
    assert b"TITLE-CANARY" not in everything_on_disk(plain_db)
