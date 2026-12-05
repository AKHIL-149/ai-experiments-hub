"""The `report` command on the synthetic person."""
import json
import os
import stat

import pytest

from src.cli import main


@pytest.fixture(scope="module")
def db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("report") / "a.db"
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


def test_the_default_report_is_the_last_28_days_in_the_data_folder(db, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("PA_DATA_DIR", str(tmp_path))
    code, out, _ = run(capsys, *db, "report", "--perms", "99")
    assert code == 0
    assert out.startswith("2026-04-27 to 2026-05-24 (28 days)") and "counted back from 2026-05-24" in out
    assert "Commits                      86  (+30% against the 28 days before)" in out
    assert "finding in this period" in out or "findings in this period" in out
    path = tmp_path / "reports" / "report-2026-04-27-2026-05-24.html"
    assert path.exists() and stat.S_IMODE(os.stat(path).st_mode) == 0o600 and f"wrote {path}" in out
    assert "Activity report, 2026-04-27 to 2026-05-24" in path.read_text()


def test_a_month_with_its_numbers_as_json(db, capsys, tmp_path):
    out_html, out_json = tmp_path / "m.html", tmp_path / "m.json"
    code, out, _ = run(capsys, *db, "report", "--period", "month:2026-03", "--no-insights", "--out", str(out_html),
                       "--json", str(out_json))
    assert code == 0 and "finding" not in out and "counted back" not in out
    j = json.loads(out_json.read_text())
    commits = next(k for k in j["kpis"] if k["key"] == "commits")
    assert commits["value"] == 81                                   # the same as `ask "commits in March"`
    assert j["start"] == "2026-03-01" and j["days"] == 31 and len(j["by_day"]) == 31 and j["previous"] == ["2026-01-29", "2026-02-28"]
    assert stat.S_IMODE(os.stat(out_json).st_mode) == 0o600


@pytest.mark.parametrize("args, message", [
    (["--period", "fortnight"], "cannot read the period 'fortnight'"),
    (["--period", "month:2025-01"], "no data from 2025-01-01 to 2025-01-31"),
    (["--today", "soon"], "--today must be a date"),
    (["--perms", "50"], "--perms must be at least 99"),
])
def test_bad_options(db, capsys, tmp_path, args, message):
    code, _, err = run(capsys, *db, "report", "--no-insights", "--out", str(tmp_path / "x.html"), *args)
    assert code == 1 and message in err and not (tmp_path / "x.html").exists()


def test_an_empty_database_is_an_error(tmp_path, capsys):
    code, _, err = run(capsys, "--db", str(tmp_path / "e.db"), "report", "--out", str(tmp_path / "x.html"))
    assert code == 1 and "import a source first" in err
