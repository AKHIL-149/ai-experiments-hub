import sqlite3

import pytest

from src import cli
from src.core.privacy import storage_report
from tests.test_privacy import load


@pytest.fixture(scope="module")
def default_load(synth, tmp_path_factory):
    out, truth = synth
    path = tmp_path_factory.mktemp("rep") / "a.db"
    load(out, path)
    return path, truth


def by_kind(report):
    return {r["kind"]: r for r in report}


def test_report_has_one_row_per_source_with_the_right_counts(default_load):
    path, truth = default_load
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    r = by_kind(storage_report(conn))
    c = truth["counts"]
    assert r["chrome"]["events"] == c["chrome_visits"] and r["git"]["events"] == c["git_commits_me"]
    assert r["ics"]["events"] == c["ics_meetings"] + c["ics_allday"] and r["notes"]["events"] == c["notes"]
    assert r["mbox"]["events"] == c["mbox_sent"] + c["mbox_received"]
    assert r["chrome"]["first_ts"] < r["chrome"]["last_ts"]


def test_report_says_where_titles_are_and_are_not_stored(default_load):
    path, _ = default_load
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    r = by_kind(storage_report(conn))
    assert r["chrome"]["titles_stored"] == 0                      # page titles are off by default
    assert r["mbox"]["titles_stored"] == r["mbox"]["events"]       # subjects are on by default
    assert r["git"]["titles_stored"] == r["git"]["events"]


def test_report_lists_the_extra_fields_each_source_keeps(default_load):
    path, _ = default_load
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    r = by_kind(storage_report(conn))
    assert r["chrome"]["meta_keys"] == ["nav"]
    assert r["git"]["meta_keys"] == ["added", "deleted", "files", "merge"]
    assert r["mbox"]["meta_keys"] == ["bulk", "reply", "thread"]
    assert r["ics"]["meta_keys"] == ["attendees", "busy", "recurring"]
    assert r["notes"]["meta_keys"] == ["created_ts", "headings", "links", "words"]


def test_report_counts_domains_not_addresses(default_load):
    path, _ = default_load
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    r = by_kind(storage_report(conn))
    assert r["chrome"]["distinct_categories"] == 8              # the eight sites of the made-up person


def test_report_on_an_empty_database(db):
    assert storage_report(db) == []


def test_report_for_a_source_with_no_events(db):
    db.execute("INSERT INTO sources (kind,label,path_hash,first_imported_at,last_imported_at) VALUES ('notes','empty','h',0,0)")
    (row,) = storage_report(db)
    assert row["events"] == 0 and row["titles_stored"] == 0 and row["meta_keys"] == [] and row["first_ts"] is None


def test_the_privacy_command_prints_it_in_words(default_load, capsys):
    path, _ = default_load
    assert cli.main(["--db", str(path), "privacy"]) == 0
    out = capsys.readouterr().out
    assert "chrome History" in out and "no titles or subjects stored" in out
    assert "have a title or subject stored" in out            # for the sources that keep them
    assert "extra fields: nav" in out


def test_the_privacy_command_on_an_empty_database(tmp_path, capsys):
    assert cli.main(["--db", str(tmp_path / "e.db"), "privacy"]) == 0
    assert "nothing stored" in capsys.readouterr().out
