"""The `forecast` and `suggest` commands on the synthetic person (seed 7, 2026-01-05 to 2026-05-24)."""
import json
import os
import stat

import pytest

from src.cli import main


@pytest.fixture(scope="module")
def db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("forecast") / "a.db"
    base = ["--db", str(path), "--tz", "Europe/Berlin"]
    assert main(base + ["import", "chrome", str(out / "chrome" / "History")]) == 0
    assert main(base + ["import", "git", str(out / "repo"), "--author", "maya@example.org"]) == 0
    assert main(base + ["import", "ics", str(out / "calendar.ics")]) == 0
    assert main(base + ["import", "notes", str(out / "notes")]) == 0
    assert main(base + ["import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org"]) == 0
    return base


def run(capsys, *args):
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_the_forecast_says_how_each_method_was_judged(db, capsys):
    code, out, _ = run(capsys, *db, "forecast")
    assert code == 0
    assert out.startswith("Forecast for 2026-05-25 to 2026-05-31, the 7 days after your data ends")
    assert "the first 10 weeks chose a method, the last 6 judged it" in out and "at least 5% below" in out
    assert out.count("kept: ") + out.count("baseline: ") == 9
    assert "the level changed around 2026-03-1" in out                     # last activity: the planted shift on 2026-03-16
    assert "Mon 25   Tue 26" in out and "held-out days" in out


def test_one_metric_in_detail_and_as_json(db, capsys, tmp_path):
    path = tmp_path / "f.json"
    code, out, _ = run(capsys, *db, "forecast", "--metric", "commits", "--metric", "last_hour", "--detail", "--json", str(path))
    assert code == 0 and "commits: each day's forecast and 80% range" in out and "week of" in out
    assert "time on work" not in out
    j = json.loads(path.read_text())
    assert [m["metric"] for m in j["metrics"]] == ["commits", "last_hour"] and len(j["metrics"][0]["weekly_errors"]) == 16
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_an_unknown_metric_is_an_error(db, capsys):
    code, _, err = run(capsys, *db, "forecast", "--metric", "mood")
    assert code == 1 and "cannot forecast mood" in err


def test_suggest_shows_nothing_here_and_says_why(db, capsys, tmp_path):
    path = tmp_path / "s.json"
    code, out, _ = run(capsys, *db, "suggest", "--perms", "199", "--json", str(path))
    assert code == 0 and "written before looking at any data" in out and "before 2026-04-13" in out
    assert "Nothing to suggest: no comparison passed." in out                # nothing like these was planted in this person
    assert "meetings_focus: Is there less focus time on weekdays with meetings?\n    too few days" in out
    j = json.loads(path.read_text())
    assert [c["shown"] for c in j["comparisons"]] == [False, False, False] and stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_suggest_evidence_lists_the_days(db, capsys):
    code, out, _ = run(capsys, *db, "suggest", "--perms", "199", "--evidence", "late_night_next_focus")
    assert code == 0 and out.startswith("late_night_next_focus: Is there less focus time") and "in_group" in out
    code, _, err = run(capsys, *db, "suggest", "--perms", "199", "--evidence", "nope")
    assert code == 1 and "no comparison 'nope'" in err


@pytest.mark.parametrize("cmd", [["forecast"], ["suggest"]])
def test_an_empty_database_is_an_error(tmp_path, capsys, cmd):
    code, _, err = run(capsys, "--db", str(tmp_path / "e.db"), *cmd)
    assert code == 1 and "import a source first" in err


def test_suggest_needs_enough_shuffles(db, capsys):
    code, _, err = run(capsys, *db, "suggest", "--perms", "50")
    assert code == 1 and "--perms must be at least 99" in err
