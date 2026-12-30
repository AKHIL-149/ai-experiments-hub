"""Alerts about one happening are shown as one. Every post here is made up."""
from datetime import datetime, timezone

from src import alerts, grouping
from src.pipeline import Pipeline
from src.web import Reader, shown

from .conftest import T0 as NOW


def chatter(n=200):
    return [f"ordinary remark number {i}" for i in range(n)]


def match(n=10):
    return [f"ashford score again, rovers cannot cope {i}" for i in range(n)]


def test_words_in_the_same_posts_are_one_happening():
    assert grouping.assign([(1, "ashford"), (2, "rovers")], [], match() + chatter()) == {2: 1}


def test_words_in_different_posts_stay_apart():
    posts = [f"comet seen {i}" for i in range(10)] + [f"strike called {i}" for i in range(10)] + chatter()
    assert grouping.assign([(1, "comet"), (2, "strike")], [], posts) == {}


def test_a_few_shared_posts_are_not_enough():
    posts = [f"comet strike {i}" for i in range(grouping.LEAST - 1)] + chatter()
    assert grouping.assign([(1, "comet"), (2, "strike")], [], posts) == {}


def test_the_shared_part_must_be_a_fair_part_of_the_smaller_word():
    posts = [f"comet strike {i}" for i in range(6)] + [f"comet {i}" for i in range(50)] + [f"strike {i}" for i in range(50)] + chatter(5000)
    assert grouping.assign([(1, "comet"), (2, "strike")], [], posts) == {}


def test_a_word_that_is_everywhere_joins_nothing():
    posts = [f"comet today {i}" for i in range(10)] + [f"today {i}" for i in range(100)]
    assert grouping.assign([(1, "today"), (2, "comet")], [], posts) == {}


def test_one_text_pasted_many_times_counts_once():
    assert grouping.assign([(1, "ashford"), (2, "rovers")], [], ["ashford rovers"] * 50 + chatter(2000)) == {}


def test_a_new_alert_joins_the_happening_an_earlier_one_belongs_to():
    assert grouping.assign([(9, "rovers")], [(4, "ashford", 2)], match() + chatter()) == {9: 2}


def test_a_word_inside_another_word_does_not_count():
    posts = [f"ashfordshire rovers {i}" for i in range(10)] + chatter()
    assert grouping.assign([(1, "ashford"), (2, "rovers")], [], posts) == {}


def test_a_word_can_join_through_one_that_has_just_joined():
    posts = [f"ashford rovers {i}" for i in range(10)] + [f"rovers keeper {i}" for i in range(10)] + chatter()
    assert grouping.assign([(1, "ashford"), (2, "rovers"), (3, "keeper")], [], posts) == {2: 1, 3: 1}


def test_a_small_word_inside_a_much_bigger_one_joins_it():
    posts = [f"rovers penalty {i}" for i in range(10)] + [f"rovers {i}" for i in range(190)] + chatter(2000)
    assert grouping.assign([(1, "rovers"), (2, "penalty")], [], posts) == {2: 1}


def row(opened, kind, term, happening=None, closed=None):
    detail = {"sources": {"bluesky": {"mentions": 30, "times": 5.0, "usual": 6.0}}}
    if kind == "story":
        detail = {"sources": {"bluesky": {"mentions": 30, "times": 5.0}, "wikipedia": {"mentions": 3, "first": NOW}}, "headlines": []}
    if happening is not None:
        detail["happening"] = happening
    return (opened, closed, kind, term, detail, "")


def test_rows_are_headed_by_the_story_else_by_the_first():
    rows = [row(30, "spike", "rovers", 1), row(20, "story", "ashford city", 1), row(15, "spike", "comet", 7), row(10, "spike", "ashford", 1)]
    got = [(head[3], [r[3] for r in rest]) for head, rest in grouping.headed(rows)]
    assert got == [("ashford city", ["ashford", "rovers"]), ("comet", [])]
    assert [head[3] for head, _ in grouping.headed([rows[0], rows[3]])] == ["ashford"]


def test_rows_without_a_happening_are_left_alone():
    assert len(grouping.headed([row(2, "spike", "one"), row(1, "spike", "two")])) == 2


def test_a_happening_is_open_while_any_of_its_alerts_is():
    ended, going = row(10, "spike", "ashford", 1, closed=99), row(20, "spike", "rovers", 1)
    entry = shown(ended, [going])
    assert entry["open"] and entry["same"] == [alerts.sentence("spike", "rovers", going[4])]
    assert not shown(ended, [])["open"]


def candidate(term, kind="spike"):
    return alerts.Candidate(kind, term, 9.0, {"sources": {"bluesky": {"mentions": 30, "times": 5.0, "usual": 6.0}}})


def happenings(store):
    with store.db, store.db.cursor() as cur:
        cur.execute("SELECT term, COALESCE(happening, id) = id FROM alerts ORDER BY id")
        return cur.fetchall()


async def test_the_pipeline_joins_and_the_store_remembers(store):
    class Posts:
        async def posts(self, since, until):
            return match() + chatter()

    pipeline = Pipeline.__new__(Pipeline)
    pipeline.store, pipeline.bus = store, Posts()
    first = store.raise_alerts(NOW, [candidate("ashford")])
    assert await pipeline._group(NOW, first) == {}
    second = store.raise_alerts(NOW + 60, [candidate("ashford"), candidate("rovers"), candidate("comet")])
    joined = await pipeline._group(NOW + 60, second)
    assert list(joined.values()) == ["ashford"]
    assert happenings(store) == [("ashford", True), ("rovers", False), ("comet", True)]
    (head, rest), _ = sorted(grouping.headed(store.alerts_at(NOW + 120)), key=lambda g: -len(g[1]))
    assert head[3] == "ashford" and [r[3] for r in rest] == ["rovers"]
    store.raise_alerts(NOW + 120, [candidate("rovers")])                 # seeing it again must not undo the join
    assert happenings(store)[1] == ("rovers", False)
    assert [t for _, t, _ in store.joinable(NOW + 120, [])] == ["ashford", "rovers", "comet"]


def test_only_recent_or_open_alerts_can_be_joined(store):
    store.raise_alerts(NOW, [candidate("ashford"), alerts.Candidate("volume", "bluesky", 9.0, {"per_minute": 9, "usual": 1, "times": 9.0})])
    assert [t for _, t, _ in store.joinable(NOW, [])] == ["ashford"]
    store.raise_alerts(NOW + 700, [])                                    # ends both
    assert store.joinable(NOW + 700, []) != [] and store.joinable(NOW + grouping.RECENT_S + 1, []) == []


def test_the_dashboard_gets_one_entry_for_a_happening(store):
    ids = [i for i, _ in store.raise_alerts(NOW, [candidate("ashford")])]
    ids += [i for i, _ in store.raise_alerts(NOW + 30, [candidate("ashford"), candidate("rovers")])]
    store.join({ids[1]: ids[0]})
    reader = Reader.__new__(Reader)
    reader.use, reader.clock, reader.forecasts = lambda read: read(store), lambda: NOW + 60, lambda now: []
    (entry,) = reader.snapshot()["alerts"]
    assert len(entry["same"]) == 1 and '"rovers"' in entry["same"][0]


def test_of_those_raised_together_the_first_given_heads():
    rows = [row(10, "spike", "strong", 1), row(10, "spike", "weak", 1)]           # as the database orders them
    assert grouping.headed(rows)[0][0][3] == "strong"
