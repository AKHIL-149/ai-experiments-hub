"""The `insights` command."""
import json

import pytest

from src.cli import main


@pytest.fixture(scope="module")
def db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("cli") / "a.db"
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


def test_insights_lists_the_findings_by_kind(db, capsys):
    code, out, _ = run(capsys, *db, "insights")
    assert code == 0
    assert "140 days (2026-01-05 .. 2026-05-24, day starts 04:00)" in out and "999 shuffles each" in out
    order = [out.index(t) for t in ("Changes", "Weekdays", "Times of the week", "Unusual weeks", "Unusual days")]
    assert order == sorted(order)
    assert "* q=" in out and "weekday:meeting_min:Wed" in out and "Wednesdays have more time in meetings" in out
    assert "day:visits:2026-02-20" in out and "trend:commits" not in out                    # not significant: not listed
    assert "--all lists them" in out


def test_all_lists_what_was_not_found_too(db, capsys):
    _, plain, _ = run(capsys, *db, "insights", "--perms", "199")
    _, every, _ = run(capsys, *db, "insights", "--perms", "199", "--all")
    assert len(every) > 3 * len(plain)
    assert "trend:commits" in every and "[told as change:last_hour]" in every and "[part of the week of 2026-04-06]" in every


def test_evidence_shows_one_finding_in_full(db, capsys):
    code, out, _ = run(capsys, *db, "insights", "--evidence", "weekday:meeting_min:Wed", "--rows", "5")
    lines = out.splitlines()
    assert code == 0 and lines[0] == "weekday:meeting_min:Wed  (reported)"
    assert "method: mean on wednesdays minus mean on other weekdays" in out and "q = " in out and "big enough to matter: yes" in out
    assert "evidence (100 rows, first 5):" in out and len(lines) - lines.index("evidence (100 rows, first 5):") == 7   # header + 5
    code, out, _ = run(capsys, *db, "insights", "--evidence", "day:visits:2026-02-20")
    assert code == 0 and "z = +" in out and "this day" in out and "439" in out


def test_truth_scores_the_findings(db, capsys, synth):
    out_dir, _ = synth
    code, out, _ = run(capsys, *db, "insights", "--truth", str(out_dir / "truth.json"))
    assert code == 0 and "5 of 6 planted patterns found" in out
    assert "MISSED  trend_commits" in out and "measured: Commits rose" in out
    assert "found   vacation" in out and "0 findings about the streams planted with no structure" in out


def test_seed_and_perms_change_only_the_p_values(db, capsys):
    _, a, _ = run(capsys, *db, "insights", "--evidence", "trend:commits", "--perms", "199", "--seed", "1")
    _, b, _ = run(capsys, *db, "insights", "--evidence", "trend:commits", "--perms", "199", "--seed", "1")
    _, c, _ = run(capsys, *db, "insights", "--evidence", "trend:commits", "--perms", "199", "--seed", "2")
    assert a == b and a != c
    assert a.splitlines()[1] == c.splitlines()[1]                                           # same sentence


def test_day_start_changes_what_a_day_is(db, capsys):
    _, out, _ = run(capsys, *db, "insights", "--perms", "99", "--day-start", "0")
    assert "day starts 00:00" in out


@pytest.mark.parametrize("args,message", [(["--evidence", "no:such"], "no finding called"), (["--perms", "10"], "at least 99"),
                                          (["--alpha", "1.5"], "between 0 and 1"), (["--day-start", "13"], "0 to 12"),
                                          (["--rows", "0"], "at least 1"), (["--truth", "/dev/null/none.json"], "cannot read")])
def test_insights_refuses_bad_input(db, capsys, args, message):
    code, _, err = run(capsys, *db, "insights", *args)
    assert code == 1 and message in err


def test_a_truth_file_that_is_not_json(db, capsys, tmp_path):
    bad = tmp_path / "truth.json"
    bad.write_text("{not json")
    code, _, err = run(capsys, *db, "insights", "--truth", str(bad))
    assert code == 1 and "cannot read" in err


def test_insights_on_an_empty_database(tmp_path, capsys):
    code, out, _ = run(capsys, "--db", str(tmp_path / "empty.db"), "insights")
    assert code == 0 and "nothing to show" in out


def test_insights_uses_the_rules_file(db, capsys, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"leisure": ["github.com", "stackoverflow.com", "docs.python.org"]}))
    _, plain, _ = run(capsys, *db, "insights", "--evidence", "weekday:work_min:weekend", "--perms", "99")
    _, moved, _ = run(capsys, *db, "--classes", str(rules), "insights", "--evidence", "weekday:work_min:weekend", "--perms", "99")
    assert plain.splitlines()[1] != moved.splitlines()[1]
