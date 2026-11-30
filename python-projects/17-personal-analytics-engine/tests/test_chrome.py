import sqlite3

import pytest

from src.connectors.base import ConnectorError
from src.connectors.chrome import ChromeHistory
from tests.conftest import WEBKIT, make_history

T0 = 1772366400   # 2026-03-01 12:00:00 UTC


def read(path, **kw):
    c = ChromeHistory(path, **kw)
    return list(c.read()), c


def test_keeps_the_domain_only(tmp_path):
    h = make_history(tmp_path / "H", [("https://www.Example.com/a/b?token=SECRET&q=x#frag", "Title", T0, 0, 1)])
    (ev,), _ = read(h)
    assert ev.category == "example.com" and ev.kind == "visit"
    assert "SECRET" not in repr(ev) and "/a/b" not in repr(ev)


def test_time_is_converted_exactly(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/", "t", T0, 0, 0)])
    (ev,), _ = read(h)
    assert ev.start_ts == T0


def test_local_offset_follows_daylight_saving(tmp_path):
    winter = T0
    summer = 1782907200  # 2026-07-01 12:00 UTC
    h = make_history(tmp_path / "H", [("https://a.com/", "t", winter, 0, 0), ("https://b.com/", "t", summer, 0, 0)])
    evs, _ = read(h, tz="Europe/Berlin")
    assert [e.tz_offset_min for e in evs] == [60, 120]


def test_unknown_timezone_name_falls_back_to_utc(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/", "t", T0, 0, 0)])
    (ev,), _ = read(h, tz="Not/AZone")
    assert ev.tz_offset_min == 0


def test_duration_becomes_an_end_time_only_when_sane(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/1", "t", T0, 90, 0), ("https://a.com/2", "t", T0 + 1, 0, 0),
                                      ("https://a.com/3", "t", T0 + 2, 25 * 3600, 0)])
    evs, _ = read(h)
    assert evs[0].end_ts == T0 + 90
    assert evs[1].end_ts is None
    assert evs[2].end_ts is None


def test_non_web_pages_are_skipped_and_counted(tmp_path):
    h = make_history(tmp_path / "H", [("chrome://settings/", "s", T0, 0, 0), ("file:///Users/x/y.html", "f", T0, 0, 0),
                                      ("about:blank", "a", T0, 0, 0), ("chrome-extension://abc/p.html", "e", T0, 0, 0),
                                      ("https://ok.com/", "o", T0, 0, 0)])
    evs, c = read(h)
    assert [e.category for e in evs] == ["ok.com"]
    assert c.skipped == 4


def test_web_addresses_without_a_host_are_skipped(tmp_path):
    h = make_history(tmp_path / "H", [("http:///nohost/page", "t", T0, 0, 0), ("https://", "t", T0 + 1, 0, 0), ("https://ok.com/", "t", T0 + 2, 0, 0)])
    evs, c = read(h)
    assert [e.category for e in evs] == ["ok.com"] and c.skipped == 2


def test_titles_dropped_unless_asked(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/", "My bank statement", T0, 0, 0)])
    (off,), _ = read(h)
    (on,), _ = read(h, keep_titles=True)
    assert off.title is None and on.title == "My bank statement"


def test_navigation_type_is_the_low_byte_of_transition(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/", "t", T0, 0, 0x20000000 | 1)])
    (ev,), _ = read(h)
    assert ev.meta["nav"] == 1


def test_ids_are_the_visit_ids_so_a_second_read_matches(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/", "t", T0, 0, 0), ("https://a.com/", "t", T0 + 5, 0, 0)])
    first, _ = read(h)
    again, _ = read(h)
    assert [e.ext_id for e in first] == ["1", "2"] == [e.ext_id for e in again]


def test_original_file_is_never_touched(tmp_path):
    h = make_history(tmp_path / "H", [("https://a.com/", "t", T0, 0, 0)])
    before = (h.read_bytes(), h.stat().st_mtime_ns)
    read(h)
    assert (h.read_bytes(), h.stat().st_mtime_ns) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["H"]      # no copy left behind next to it


def test_reads_visits_still_in_the_write_ahead_log(tmp_path):
    path = tmp_path / "H"
    make_history(path, [("https://a.com/", "t", T0, 0, 0)])
    live = sqlite3.connect(path)             # "Chrome", still running
    live.execute("PRAGMA journal_mode = WAL")
    live.execute("PRAGMA wal_autocheckpoint = 0")
    uid = live.execute("SELECT id FROM urls").fetchone()[0]
    live.execute("INSERT INTO visits (url, visit_time) VALUES (?,?)", (uid, (T0 + 60 + WEBKIT) * 1_000_000))
    live.commit()
    assert (tmp_path / "H-wal").exists()
    evs, _ = read(path)
    live.close()
    assert len(evs) == 2


def test_reads_while_the_browser_holds_a_write_lock(tmp_path):
    path = make_history(tmp_path / "H", [("https://a.com/", "t", T0, 0, 0)])
    live = sqlite3.connect(path, isolation_level=None)
    live.execute("BEGIN EXCLUSIVE")
    evs, _ = read(path)
    live.execute("ROLLBACK")
    live.close()
    assert len(evs) == 1


def test_missing_and_non_sqlite_files_are_clear_errors(tmp_path):
    with pytest.raises(ConnectorError, match="no such file"):
        read(tmp_path / "nope")
    junk = tmp_path / "junk"
    junk.write_bytes(b"this is not a database" * 50)
    with pytest.raises(ConnectorError, match="not a Chrome history file"):
        read(junk)


def test_a_database_that_is_not_chrome_history_is_an_error(tmp_path):
    other = tmp_path / "o.db"
    c = sqlite3.connect(other)
    c.execute("CREATE TABLE t (x)")
    c.commit()
    c.close()
    with pytest.raises(ConnectorError):
        read(other)
