import json
from datetime import datetime, timezone

import pytest

from src.connectors.base import Connector, ConnectorError, Event
from src.connectors.notes import MarkdownNotes
from src.services.ingest import import_source

T = int(datetime(2026, 3, 1, 12, tzinfo=timezone.utc).timestamp())


class Fake(Connector):
    kind = "notes"

    def __init__(self, events, identity="/fake/place", fail_after=None, opts=None):
        super().__init__(identity)
        self.events, self.fail_after, self.opts = events, fail_after, opts or {}

    def options(self):
        return self.opts

    def read(self):
        for i, e in enumerate(self.events):
            if self.fail_after is not None and i == self.fail_after:
                raise ConnectorError("disk went away")
            yield e


def ev(i, **kw):
    base = dict(kind="note", ext_id=str(i), start_ts=T + i)
    base.update(kw)
    return Event(**base)


def count(db):
    return db.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def test_first_import_inserts_everything(db):
    r = import_source(db, Fake([ev(1), ev(2), ev(3)]))
    assert (r.inserted, r.updated, r.unchanged, r.skipped) == (3, 0, 0, 0) and count(db) == 3


def test_importing_the_same_source_again_changes_nothing(db):
    events = [ev(1, title="a", value=3.0, meta={"k": 1}), ev(2)]
    import_source(db, Fake(events))
    before = [tuple(r) for r in db.execute("SELECT * FROM events ORDER BY id")]
    r = import_source(db, Fake(events))
    assert (r.inserted, r.updated, r.unchanged) == (0, 0, 2)
    assert [tuple(r) for r in db.execute("SELECT * FROM events ORDER BY id")] == before
    assert db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1


def test_a_changed_event_is_updated_in_place_and_new_ones_are_added(db):
    import_source(db, Fake([ev(1, title="old", value=1.0), ev(2)]))
    r = import_source(db, Fake([ev(1, title="new", value=9.0), ev(2), ev(3)]))
    assert (r.inserted, r.updated, r.unchanged) == (1, 1, 1)
    row = db.execute("SELECT title, value FROM events WHERE ext_id = '1'").fetchone()
    assert (row["title"], row["value"]) == ("new", 9.0) and count(db) == 3


@pytest.mark.parametrize("field,old,new", [("end_ts", None, T + 99), ("tz_offset_min", 0, 60), ("category", "a", "b"),
                                           ("meta", {"x": 1}, {"x": 2}), ("kind", "note", "commit"), ("start_ts", T + 1, T + 5)])
def test_every_field_counts_as_a_change(db, field, old, new):
    import_source(db, Fake([ev(1, **{field: old})]))
    r = import_source(db, Fake([ev(1, **{field: new})]))
    assert r.updated == 1


def test_events_that_disappear_from_the_source_stay(db):
    import_source(db, Fake([ev(1), ev(2)]))
    import_source(db, Fake([ev(2)]))
    assert count(db) == 2          # a browser that trims its history must not shrink ours


def test_the_same_event_id_in_a_different_place_is_a_different_source(db):
    import_source(db, Fake([ev(1)], identity="/one"))
    import_source(db, Fake([ev(1)], identity="/two"))
    assert count(db) == 2 and db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 2


def test_a_failure_half_way_leaves_the_database_as_it_was(db):
    import_source(db, Fake([ev(1)], identity="/keep"))
    snapshot = [tuple(r) for r in db.execute("SELECT * FROM events")]
    with pytest.raises(ConnectorError, match="disk went away"):
        import_source(db, Fake([ev(10), ev(11), ev(12)], identity="/new", fail_after=2))
    assert [tuple(r) for r in db.execute("SELECT * FROM events")] == snapshot
    assert db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1       # not even the half-made source row


def test_a_failure_during_a_repeat_import_keeps_the_earlier_import(db):
    import_source(db, Fake([ev(1, title="v1"), ev(2)]))
    with pytest.raises(ConnectorError):
        import_source(db, Fake([ev(1, title="v2"), ev(2), ev(3)], fail_after=2))
    assert db.execute("SELECT title FROM events WHERE ext_id='1'").fetchone()[0] == "v1" and count(db) == 2


@pytest.mark.parametrize("bad", [dict(kind="mystery"), dict(ext_id=""), dict(start_ts=5), dict(start_ts=99999999999),
                                 dict(end_ts=T - 1)])
def test_events_the_database_would_not_accept_are_skipped_and_counted(db, bad):
    c = Fake([ev(1, **bad), ev(2)])
    r = import_source(db, c)
    assert r.inserted == 1 and r.skipped == 1 and count(db) == 1
    assert any("would not accept" in k for k in r.skip_reasons)


def test_skips_and_warnings_from_the_connector_are_in_the_report(db):
    c = Fake([ev(1)])
    c.skip("something odd")
    c.warn("careful")
    r = import_source(db, c)
    assert r.skip_reasons == {"something odd": 1} and r.warnings == ["careful"]


def test_source_row_records_label_options_and_times(db):
    import_source(db, Fake([ev(1)], identity="/a/b/My Notes", opts={"keep_titles": False}))
    s = db.execute("SELECT * FROM sources").fetchone()
    assert s["label"] == "My Notes" and json.loads(s["options"]) == {"keep_titles": False} and s["kind"] == "notes"
    assert "/a/b" not in s["path_hash"]           # the path is stored only as a hash


def test_label_can_be_chosen_and_options_follow_the_latest_import(db):
    import_source(db, Fake([ev(1)], opts={"a": 1}), label="Journal")
    import_source(db, Fake([ev(1)], opts={"a": 2}), label="Journal v2")
    s = db.execute("SELECT label, options FROM sources").fetchone()
    assert s["label"] == "Journal v2" and json.loads(s["options"]) == {"a": 2}


def test_unknown_source_kind_is_refused(db):
    class Odd(Fake):
        kind = "telepathy"
    with pytest.raises(ConnectorError, match="unknown source kind"):
        import_source(db, Odd([ev(1)]))


def test_a_real_connector_end_to_end(db, tmp_path):
    (tmp_path / "a.md").write_text("# Hi\n\nthere\n")
    r = import_source(db, MarkdownNotes(tmp_path), label="Notes")
    assert r.inserted == 1 and r.summary() == "Notes (notes): 1 new, 0 changed, 0 already there"
