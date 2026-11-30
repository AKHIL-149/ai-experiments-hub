import sqlite3

import pytest

from src.cli import main
from src.core import config
from src.core.config import get_settings, system_timezone_name
from src.core.tzutil import get_tz, offset_minutes


def test_settings_follow_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("PA_TZ", "Asia/Kolkata")
    monkeypatch.delenv("PA_DB_PATH", raising=False)
    s = get_settings()
    assert s.data_dir == tmp_path / "d" and s.db_path == tmp_path / "d" / "analytics.db" and s.tz == "Asia/Kolkata"
    monkeypatch.setenv("PA_DB_PATH", str(tmp_path / "x.db"))
    assert get_settings().db_path == tmp_path / "x.db"


def test_default_database_lives_inside_the_projects_data_folder(monkeypatch):
    for k in ("PA_DATA_DIR", "PA_DB_PATH", "PA_TZ"):
        monkeypatch.delenv(k, raising=False)
    s = get_settings()
    assert s.db_path == config.ROOT / "data" / "analytics.db" and s.tz


def test_system_timezone_is_a_usable_name():
    name = system_timezone_name()
    assert isinstance(name, str) and name
    assert get_tz(name) is not None


def test_timezone_helpers():
    assert offset_minutes(1772366400, get_tz("Europe/Berlin")) == 60
    assert offset_minutes(1782907200, get_tz("Europe/Berlin")) == 120
    assert offset_minutes(0, get_tz("Asia/Kolkata")) == 330
    assert get_tz("no such zone").utcoffset(None).total_seconds() == 0


def run(db, *args):
    return main(["--db", str(db), "--tz", "Europe/Berlin", *args])


def test_synth_then_import_everything_then_list_sources(tmp_path, capsys):
    out, db = tmp_path / "s", tmp_path / "a.db"
    assert main(["synth", str(out), "--days", "63", "--seed", "5"]) == 0
    assert "wrote the synthetic person (63 days)" in capsys.readouterr().out
    assert run(db, "import", "chrome", str(out / "chrome" / "History")) == 0
    assert run(db, "import", "git", str(out / "repo"), "--author", "maya@example.org") == 0
    assert run(db, "import", "ics", str(out / "calendar.ics")) == 0
    assert run(db, "import", "notes", str(out / "notes"), "--label", "Journal") == 0
    assert run(db, "import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org") == 0
    capsys.readouterr()
    assert run(db, "sources") == 0
    listing = capsys.readouterr().out
    for kind in ("chrome", "git", "ics", "notes", "mbox"):
        assert kind in listing
    assert "Journal" in listing and "events" in listing
    n = sqlite3.connect(db).execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert n > 1000


def test_second_import_reports_nothing_new(tmp_path, capsys):
    out, db = tmp_path / "s", tmp_path / "a.db"
    main(["synth", str(out), "--days", "56"])
    run(db, "import", "notes", str(out / "notes"))
    capsys.readouterr()
    run(db, "import", "notes", str(out / "notes"))
    assert "0 new, 0 changed" in capsys.readouterr().out


def test_skips_and_warnings_are_printed(tmp_path, capsys):
    out, db = tmp_path / "s", tmp_path / "a.db"
    main(["synth", str(out), "--days", "56"])
    capsys.readouterr()
    run(db, "import", "chrome", str(out / "chrome" / "History"))
    assert "skipped 15: not a web page" in capsys.readouterr().out
    bad = tmp_path / "w.ics"
    bad.write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nDTSTART:20260101T100000Z\nRRULE:FREQ=MONTHLY;BYSETPOS=1;BYDAY=MO\nEND:VEVENT\nEND:VCALENDAR\n")
    run(db, "import", "ics", str(bad))
    assert "warning:" in capsys.readouterr().out


def test_errors_exit_with_one_and_say_why(tmp_path, capsys):
    db = tmp_path / "a.db"
    assert run(db, "import", "ics", str(tmp_path / "nope.ics")) == 1
    err = capsys.readouterr().err
    assert "error: no such file" in err
    assert run(db, "import", "git", str(tmp_path)) == 1


def test_sources_on_an_empty_database(tmp_path, capsys):
    assert run(tmp_path / "e.db", "sources") == 0
    assert "nothing imported yet" in capsys.readouterr().out


def test_mbox_needs_your_address(tmp_path, capsys):
    with pytest.raises(SystemExit):
        run(tmp_path / "a.db", "import", "mbox", str(tmp_path / "m.mbox"))


def test_options_reach_the_connectors(tmp_path):
    out, db = tmp_path / "s", tmp_path / "a.db"
    main(["synth", str(out), "--days", "56"])
    run(db, "import", "chrome", str(out / "chrome" / "History"), "--keep-titles")
    run(db, "import", "notes", str(out / "notes"), "--no-titles")
    run(db, "import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org", "--no-subjects")
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind='visit' AND title LIKE 'TITLE-CANARY%'").fetchone()[0] > 0
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind='note' AND title IS NOT NULL").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind LIKE 'email%' AND title IS NOT NULL").fetchone()[0] == 0
