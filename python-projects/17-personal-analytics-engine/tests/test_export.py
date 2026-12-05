"""The snapshot and the export zip: plain values, formulas made harmless, the same data giving the same file, owner-only."""
import csv
import io
import json
import os
import stat
import zipfile
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.cli import main
from src.core.db import connect
from src.export import Snapshot, _local, bundle, events_table, plain, safe_cell, to_csv


@pytest.fixture(scope="module")
def db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("export") / "a.db"
    base = ["--db", str(path), "--tz", "Europe/Berlin"]
    assert main(base + ["import", "chrome", str(out / "chrome" / "History")]) == 0
    assert main(base + ["import", "git", str(out / "repo"), "--author", "maya@example.org"]) == 0
    assert main(base + ["import", "ics", str(out / "calendar.ics")]) == 0
    assert main(base + ["import", "notes", str(out / "notes")]) == 0
    assert main(base + ["import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org"]) == 0
    return path


@pytest.fixture(scope="module")
def snap(db):
    conn = connect(db)
    try:
        return Snapshot.read(conn)
    finally:
        conn.close()


@pytest.fixture(scope="module")
def zipped(snap):
    return bundle(snap, when="test")


def test_plain_turns_numpy_dates_and_nan_into_json_values():
    v = plain({"a": np.int64(3), "b": np.float32(1.5), "c": float("nan"), "d": date(2026, 3, 1), "e": [np.bool_(True), None],
               "f": pd.DataFrame({"x": [1.0, np.nan]}), "g": pd.Timestamp("2026-03-02"), "h": float("inf"), "i": pd.NaT})
    assert v == {"a": 3, "b": 1.5, "c": None, "d": "2026-03-01", "e": [True, None], "f": [{"x": 1.0}, {"x": None}],
                 "g": "2026-03-02", "h": None, "i": None}
    json.dumps(v, allow_nan=False)


@pytest.mark.parametrize("text, want", [("=1+1", "'=1+1"), ("+33 1", "'+33 1"), ("-x", "'-x"), ("@sum", "'@sum"), ("\tx", "'\tx"),
                                        ("\rx", "'\rx"), ("github.com", "github.com"), ("a=b", "a=b"), (5, 5), (-5.0, -5.0)])
def test_a_cell_a_spreadsheet_would_run_gets_an_apostrophe(text, want):
    assert safe_cell(text) == want


def test_csv_quotes_and_escapes_text_and_leaves_missing_cells_empty():
    text = to_csv(pd.DataFrame({"title": ['=HYPERLINK("http://x")', "a,b"], "value": [1.5, float("nan")]}))
    rows = list(csv.reader(io.StringIO(text)))
    assert rows == [["title", "value"], ['\'=HYPERLINK("http://x")', "1.5"], ["a,b", ""]]


def test_times_are_written_in_the_local_time_they_happened_in():
    assert _local(1_772_000_000, 60) == "2026-02-25T07:13:20+01:00"
    assert _local(1_772_000_000, -300) == "2026-02-25T01:13:20-05:00"
    assert _local(None, 0) is None and _local(float("nan"), 0) is None


def test_a_title_that_looks_like_a_formula_is_exported_harmlessly(tmp_path):
    conn = connect(tmp_path / "t.db")
    conn.execute("INSERT INTO sources (kind, label, path_hash, first_imported_at, last_imported_at) VALUES ('ics', 'cal', 'h', 1, 1)")
    conn.execute("INSERT INTO events (source_id, kind, ext_id, start_ts, end_ts, tz_offset_min, title, category, meta) VALUES "
                 "(1, 'meeting', 'e1', 1772000000, 1772003600, 60, '=cmd|'' /C calc''!A0', '@team', '{\"attendees\": 3}')")
    conn.commit()
    snap = Snapshot.read(conn)
    rows = list(csv.DictReader(io.StringIO(to_csv(events_table(snap.events)))))
    assert rows[0]["title"] == "'=cmd|' /C calc'!A0" and rows[0]["category"] == "'@team"
    assert rows[0]["start"] == "2026-02-25T07:13:20+01:00" and rows[0]["end"] == "2026-02-25T08:13:20+01:00"
    assert rows[0]["kind"] == "meeting" and rows[0]["source"] == "ics" and json.loads(rows[0]["extra"]) == {"attendees": 3}


def test_the_zip_holds_every_file_and_every_event(snap, zipped):
    z = zipfile.ZipFile(io.BytesIO(zipped))
    assert z.namelist() == ["README.txt", "events.csv", "sources.csv", "days.csv", "insights.json", "report.json", "forecast.json",
                            "suggest.json"]
    events = list(csv.DictReader(io.StringIO(z.read("events.csv").decode())))
    assert len(events) == len(snap.events) and set(events[0]) == {"id", "source", "kind", "start", "end", "title", "category",
                                                                   "value", "extra"}
    assert len(list(csv.DictReader(io.StringIO(z.read("days.csv").decode())))) == 140
    sources = list(csv.DictReader(io.StringIO(z.read("sources.csv").decode())))
    assert [s["kind"] for s in sources] == ["chrome", "git", "ics", "notes", "mbox"] and "path_hash" not in sources[0]
    assert "exported test" in z.read("README.txt").decode()


def test_the_json_files_are_the_analyses(snap, zipped):
    z = zipfile.ZipFile(io.BytesIO(zipped))
    insights = json.loads(z.read("insights.json"))
    assert [i["id"] for i in insights["found"]] == [i.id for i in snap.insights()[0].found] and insights["found"][0]["evidence"]
    assert len(json.loads(z.read("forecast.json"))["metrics"]) == 9
    assert len(json.loads(z.read("suggest.json"))["comparisons"]) == 3
    report = json.loads(z.read("report.json"))
    assert report["start"] == "2026-01-05" and report["days"] == 140


def test_the_same_data_gives_the_same_zip_and_entries_are_owner_only(snap, zipped):
    assert bundle(snap, when="test") == zipped
    for info in zipfile.ZipFile(io.BytesIO(zipped)).infolist():
        assert info.date_time == (2000, 1, 1, 0, 0, 0) and stat.S_IMODE(info.external_attr >> 16) == 0o600


def test_the_analyses_are_worked_out_once(snap):
    assert snap.insights()[0] is snap.insights()[0] and snap.forecast()[0] is snap.forecast()[0]


def test_an_analysis_that_cannot_run_keeps_its_reason(tmp_path):
    snap = Snapshot.read(connect(tmp_path / "e.db"))
    assert snap.empty and snap.forecast() == (None, "there is no data yet: import a source first")
    names = zipfile.ZipFile(io.BytesIO(bundle(snap))).namelist()
    assert names == ["README.txt", "events.csv", "sources.csv", "days.csv"]


def test_the_export_command_writes_an_owner_only_zip(db, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PA_DATA_DIR", str(tmp_path))
    assert main(["--db", str(db), "export"]) == 0
    out = capsys.readouterr().out
    path = tmp_path / "exports" / f"export-{date.today()}.zip"
    assert path.exists() and stat.S_IMODE(os.stat(path).st_mode) == 0o600 and f"wrote {path}" in out and "140 days" in out
    assert zipfile.ZipFile(path).testzip() is None
    other = tmp_path / "x" / "mine.zip"
    assert main(["--db", str(db), "export", "--out", str(other)]) == 0 and other.exists()
