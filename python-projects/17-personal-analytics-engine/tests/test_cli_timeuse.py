"""The `timeuse` and `classes` commands."""
import json
from datetime import date

import pytest

from src.cli import main
from src.core.db import connect
from src.model.timeuse import compute_from_db


@pytest.fixture(scope="module")
def db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("cli") / "a.db"
    base = ["--db", str(path), "--tz", "Europe/Berlin"]
    assert main(base + ["import", "chrome", str(out / "chrome" / "History")]) == 0
    assert main(base + ["import", "git", str(out / "repo"), "--author", "maya@example.org"]) == 0
    assert main(base + ["import", "ics", str(out / "calendar.ics")]) == 0
    assert main(base + ["import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org"]) == 0
    return base


def run(capsys, *args):
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_timeuse_shows_the_latest_days(db, capsys):
    code, out, err = run(capsys, *db, "--classes", "/dev/null/none", "timeuse", "--days", "7")
    assert code == 1 and "cannot read" in err                    # an explicit rules file that cannot be read is an error, not silently ignored
    code, out, _ = run(capsys, *db, "timeuse", "--days", "7")
    lines = out.splitlines()
    assert code == 0 and lines[0].split()[:3] == ["date", "day", "work"]
    assert lines[1].startswith("2026-05-18 Mon") and lines[7].startswith("2026-05-24 Sun")
    assert "session gap 15 min" in out and "Received email" in out


def test_timeuse_for_one_day(db, capsys):
    code, out, _ = run(capsys, *db, "timeuse", "--day", "2026-02-20")
    assert code == 0 and "2026-02-20 Fri" in out
    assert "0 focus blocks" in out and "visits" in out
    lines = out.splitlines()
    head = next(i for i, line in enumerate(lines) if line.endswith(" sessions"))
    listed = [line for line in lines[head + 1:] if line.startswith("  ") and "active" in line]
    conn = connect(db[1])
    expected = compute_from_db(conn).daily.set_index("date").loc[date(2026, 2, 20), "sessions"]
    conn.close()
    assert int(lines[head].split()[0]) == len(listed) == expected and 0 < expected < 50     # that day's sessions only


def test_timeuse_settings_change_the_result(db, capsys):
    _, plain, _ = run(capsys, *db, "timeuse", "--days", "140")
    _, strict, _ = run(capsys, *db, "timeuse", "--days", "140", "--focus-min", "60")
    _, loose, _ = run(capsys, *db, "timeuse", "--days", "140", "--session-gap", "30", "--day-start", "4")
    blocks = lambda text: sum(int(line.split()[8]) for line in text.splitlines()[1:] if line[:4] == "2026")
    assert blocks(strict) < blocks(plain)
    assert "focus blocks of 60+ min" in strict and "session gap 30 min" in loose and "day starts 04:00" in loose


@pytest.mark.parametrize("args,message", [(["--day", "2026-13-01"], "date like"), (["--day", "1999-01-01"], "outside the data"),
                                          (["--focus-min", "0"], "positive"), (["--day-start", "13"], "0 to 12"),
                                          (["--days", "0"], "at least 1"), (["--session-gap", "5", "--day", "2026-02-20"], "focus_gap_s")])
def test_timeuse_refuses_bad_input(db, capsys, args, message):
    code, _, err = run(capsys, *db, "timeuse", *args)
    assert code == 1 and message in err


def test_timeuse_on_an_empty_database(tmp_path, capsys):
    code, out, _ = run(capsys, "--db", str(tmp_path / "empty.db"), "timeuse")
    assert code == 0 and "nothing to show" in out


def test_classes_lists_domains_and_takes_a_rules_file(db, capsys, tmp_path):
    code, out, _ = run(capsys, *db, "classes", "--top", "3")
    assert code == 0 and "built-in defaults only" in out
    assert "news.ycombinator.com" in out and "wikipedia.org" in out          # unclassified, most visited first
    assert out.index("news.ycombinator.com") < out.index("wikipedia.org")
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"leisure": ["news.ycombinator.com"], "other": ["youtube.com"]}))
    code, out2, _ = run(capsys, *db, "--classes", str(rules), "classes")
    leisure = next(line for line in out2.splitlines() if line.startswith("leisure"))
    assert code == 0 and str(rules) in out2 and "news.ycombinator.com" in leisure and "youtube.com" not in leisure


def test_a_rules_file_changes_timeuse(db, capsys, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"leisure": ["github.com", "stackoverflow.com", "docs.python.org", "arxiv.org"]}))
    _, plain, _ = run(capsys, *db, "timeuse", "--day", "2026-03-03")
    _, moved, _ = run(capsys, *db, "--classes", str(rules), "timeuse", "--day", "2026-03-03")
    assert plain != moved


def test_a_broken_rules_file_is_reported(db, capsys, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"work": ["https://example.com/private?q=1"]}))
    code, _, err = run(capsys, *db, "--classes", str(rules), "classes")
    assert code == 1 and "plain domain" in err


def test_the_default_rules_file_is_used_when_it_exists(db, capsys, tmp_path, monkeypatch):
    rules = tmp_path / "classes.json"
    rules.write_text(json.dumps({"work": ["wikipedia.org"]}))
    monkeypatch.setenv("PA_CLASSES", str(rules))
    code, out, _ = run(capsys, *db, "classes")
    work = next(line for line in out.splitlines() if line.startswith("work"))
    assert code == 0 and "wikipedia.org" in work and str(rules) in out
