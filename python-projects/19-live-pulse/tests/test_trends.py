"""Words, sentiment, the per-minute topic counts and the trend ranking, all with made-up messages."""
import time

import pytest

from src import trends, words
from src.bus import event_fields
from src.events import Event, parse_bluesky, parse_wikipedia, person
from src.pipeline import Pipeline
from src.store import moods
from src.topics import Topics

from .conftest import T0, post, wiki


def msg(text, who="a", source="bluesky", lang="en", ts=T0 + 1.0, ident="1-0"):
    return (ident, event_fields(Event(source, ts, lang, text, who=who)))


# ---- words ----------------------------------------------------------------------------------------------------------

def test_names_hashtags_and_words_without_filler():
    got = words.terms("bluesky", "en", "I really love the snow in New York today! #Winter2026 #winter2026")
    assert got == ["winter2026", "new york", "snow", "york"]


def test_links_and_handles_are_not_topics():
    text = "see https://example.org/page youtu.be/abc bsky.app/profile/x @someone.bsky.social www.site.com/q comet"
    assert words.terms("bluesky", "en", text) == ["comet"]


def test_possessives_numbers_and_curly_apostrophes():
    assert words.terms("bluesky", "en", "Lisbon’s 2026 #2026 don’t") == ["lisbon"]


def test_a_name_loses_filler_at_its_ends():
    assert "university of porto" in words.terms("news", "en", "The University of Porto Today")
    assert words.terms("news", "en", "The Today") == []


def test_other_languages_give_only_hashtags():
    assert words.terms("bluesky", "pt", "Muito frio em Lisboa #inverno") == ["inverno"]


def test_a_wikipedia_title_is_one_topic():
    assert words.terms("wikipedia", "en", "Mercury (planet)") == ["mercury"]
    assert words.terms("wikipedia", "de", "Frohe Weihnachten") == ["frohe weihnachten"]
    assert words.terms("wikipedia", "en", "Ox") == []


def test_a_message_has_a_limited_number_of_topics_each_once():
    names = [f"zz{c}{d}" for c in "abcde" for d in "fghij"]
    assert words.terms("bluesky", "en", " ".join(f"{n} {n}" for n in names)) == names[: words.MAX_TERMS]


def test_mood_is_judged_only_where_it_can_be():
    assert words.mood("bluesky", "en", "I love this 😍") > 0.5 > -0.5 > words.mood("news", "en", "A terrible, deadly disaster")
    assert words.mood("webhook", "?", "great") > 0
    assert words.mood("bluesky", "ja", "great") is None and words.mood("wikipedia", "en", "War") is None


# ---- who ------------------------------------------------------------------------------------------------------------

def test_accounts_become_codes_that_still_tell_people_apart():
    a, b = parse_bluesky(post()), parse_bluesky(post(did="did:plc:other"))
    assert a.who and a.who != b.who and a.who == parse_bluesky(post("x")).who
    assert "did:" not in repr(a) and len(a.who) == 16
    w = parse_wikipedia(wiki())
    assert w.who == person("SomeEditor") and "SomeEditor" not in repr(w)
    assert person(None) == "" and person("") == ""


def test_a_post_marked_as_adult_is_skipped():
    p = post()
    p["commit"]["record"]["labels"] = {"values": [{"val": "porn"}]}
    assert parse_bluesky(p) is None


def test_an_outlet_is_one_voice():
    assert event_fields(Event("news", T0, "en", "t", "BBC"))["w"] == "BBC"
    assert "w" not in event_fields(Event("bluesky", T0, "en", "t"))


# ---- counting mentions -----------------------------------------------------------------------------------------------

def rows_of(topics, **kw):
    done, rows = topics.take(T0 + 1000, **kw)
    return done, {r[2]: r[3:] for r in rows}


def test_people_are_counted_not_messages():
    t = Topics()
    t.add([msg("comet one", "a"), msg("comet two", "a"), msg("comet three", "b")])
    assert rows_of(t)[1]["comet"][0] == 2


def test_one_text_pasted_by_many_accounts_is_one_voice():
    t = Topics()
    t.add([msg("Buy Comet coins", w) for w in "abcdefgh"] + [msg("buy comet COINS", "z")])
    assert "comet" not in rows_of(t)[1]                         # one wording: under the minimum of two


def test_a_word_said_by_one_person_is_not_stored_for_bluesky_but_is_elsewhere():
    t = Topics()
    t.add([msg("zeppelin", "a"), msg("zeppelin lands", "BBC", source="news"), msg("Zeppelin", "e", source="wikipedia")])
    done, rows = t.take(T0 + 1000)
    assert sorted({r[0] for r in rows}) == ["news", "wikipedia"] and len(done) == 3


def test_one_opinion_per_person():
    t = Topics()
    t.add([msg("comet is wonderful", "a"), msg("comet is horrible", "a"), msg("comet is horrible and awful", "b")])
    people, scored, total, positive, negative = rows_of(t)[1]["comet"]
    assert (people, scored, positive, negative) == (2, 2, 1, 1)
    assert total == pytest.approx(words.mood("bluesky", "en", "comet is wonderful") + words.mood("bluesky", "en", "comet is horrible and awful"))


def test_entries_without_a_sender_count_separately_and_beats_and_junk_are_ignored():
    t = Topics()
    t.add([msg("comet here", "", ident="1-0"), msg("comet there", "", ident="2-0"), ("3-0", {"k": "b", "s": "bluesky", "t": "1"}), ("4-0", {"k": "e"})])
    assert rows_of(t)[1]["comet"][0] == 2


def test_a_minute_is_saved_only_when_it_has_settled():
    t = Topics()
    t.add([msg("comet one", "a"), msg("comet two", "b"), msg("hello", ts=T0 + 60)])
    assert t.take(T0 + 89) == ([], [])
    done, rows = t.take(T0 + 90)
    assert done == [("bluesky", float(T0))] and [r[2] for r in rows] == ["comet"]
    done, _ = t.take(T0 + 90, everything=True)
    assert done == [("bluesky", float(T0 + 60))] and t.minutes == {}


def test_a_minute_with_no_topics_is_still_recorded_as_listened_to():
    t = Topics()
    t.add([msg("the and of")])
    assert t.take(T0 + 1000) == ([("bluesky", float(T0))], [])


def test_mood_per_minute():
    got = moods([msg("I love it"), msg("I hate it"), msg("The bus is at noon"), msg("bom", lang="pt"), msg("War", source="wikipedia"), ("9-0", {"k": "e"})])
    (scored, total, positive, negative), = got.values()
    assert (scored, positive, negative) == (3, 1, 1)


# ---- ranking ---------------------------------------------------------------------------------------------------------

LEARNT = {"bluesky": (10.0, 100.0), "news": (10.0, 100.0), "wikipedia": (10.0, 100.0)}


def row(term, now, before, source="bluesky", scored=0, total=0.0):
    return (source, term, now, before, scored, total)


def test_more_than_usual_is_a_trend_and_usual_is_not():
    got = trends.rank([row("comet", 40, 50), row("weather", 40, 400)], LEARNT)     # expected 5 and 40
    assert [t.term for t in got] == ["comet"]
    assert got[0].times == pytest.approx(8.0) and got[0].score == pytest.approx(35 / 6 ** 0.5) and not got[0].learning


def test_usual_allows_for_time_not_listened():
    assert trends.usual(100, 100.0, 5.0) == 5.0 and trends.usual(100, 0.0, 5.0) == 0.0


def test_a_small_rise_is_within_chance():
    assert trends.rank([row("comet", 12, 80)], LEARNT) == []                        # expected 8


def test_never_seen_before_is_new_not_a_number():
    (t,) = trends.rank([row("comet", 20, 0)], LEARNT)
    assert t.times is None and not t.learning


@pytest.mark.parametrize("source,least", list(trends.LEAST_NOW.items()))
def test_too_few_mentions_are_never_a_trend(source, least):
    covered = {source: (10.0, 100.0)}
    assert trends.rank([row("comet", least - 1, 0, source)], covered) == []


def test_without_enough_history_it_says_it_is_learning():
    (t,) = trends.rank([row("comet", 20, 500)], {"bluesky": (10.0, trends.LEARNING_MIN - 1)})
    assert t.learning and t.times is None
    assert trends.rank([row("comet", 20, 500)], {"bluesky": (10.0, trends.LEARNING_MIN)}) == []


def test_seen_on_more_sources_comes_first():
    got = trends.rank([row("loud", 500, 0), row("quake", 30, 0, scored=10, total=-5.0), row("quake", 4, 0, "wikipedia")], LEARNT)
    assert [t.term for t in got] == ["quake", "loud"]
    assert got[0].sources == {"bluesky": 30, "wikipedia": 4} and got[0].people == 34 and got[0].mood == -0.5


def test_a_mood_needs_a_few_opinions():
    assert trends.Trend("x", scored=4, total=4.0).mood is None


def test_a_part_of_a_longer_name_is_not_listed_twice():
    got = trends.rank([row("york", 21, 0), row("new york", 20, 0), row("new", 300, 0)], LEARNT)
    assert [t.term for t in got] == ["new york"]                   # "new" is filler
    got = trends.rank([row("york", 200, 0), row("new york", 20, 0)], LEARNT)
    assert [t.term for t in got] == ["york", "new york"]           # "york" is much bigger on its own


def test_filler_saved_earlier_is_hidden():
    assert trends.rank([row("gonna", 100, 0)], LEARNT) == []


def test_the_list_is_cut():
    assert len(trends.rank([row(f"topic{i:02}", 20, 0) for i in range(30)], LEARNT, limit=5)) == 5


# ---- through the database --------------------------------------------------------------------------------------------

def fill(store, now, minutes_ago, term, people, source="bluesky"):
    m = now - minutes_ago * 60
    store.save_topics([(source, m)], [(source, m, term, people, people, -0.5 * people, 0, people)] if term else [])
    store.save(f"cov{minutes_ago}{source}{term}", [(f"{i + 1}-0", {"k": "b", "s": source, "t": str(m)}) for i in range(60)])


@pytest.fixture
def filled(store):
    with store.db, store.db.cursor() as cur:
        cur.execute("TRUNCATE topic_counts, topic_minutes, minute_mood")
    return store


def test_trending_compares_the_last_minutes_with_before(filled):
    now = T0 + 3600 * 30
    for ago in range(13, 63):
        fill(filled, now, ago, "weather", 4)
    for ago in range(3, 12):
        fill(filled, now, ago, "weather", 4)
        fill(filled, now, ago, "comet", 6)
    got, covered = filled.trending(now)
    assert covered["bluesky"] == (9.0, 50.0)
    assert [t.term for t in got] == ["comet"]
    assert got[0].people == 54 and got[0].mood == pytest.approx(-0.5) and not got[0].learning


def test_minutes_listened_without_topic_counting_are_not_history(filled):
    now = T0 + 3600 * 30
    for ago in range(13, 80):
        filled.save(f"old{ago}", [(f"{ago}-0", {"k": "b", "s": "bluesky", "t": str(now - ago * 60)})])
    fill(filled, now, 5, "comet", 20)
    (t,), covered = filled.trending(now)
    assert t.learning and covered["bluesky"] == (1.0, 0.0)


def test_saving_topics_twice_adds_and_old_ones_are_forgotten(filled):
    now = time.time()
    for _ in range(2):
        filled.save_topics([("bluesky", now)], [("bluesky", now, "comet", 3, 2, 1.0, 1, 0)])
    filled.save_topics([("bluesky", now - 8 * 86400)], [("bluesky", now - 8 * 86400, "comet", 3, 0, 0.0, 0, 0)])
    (row_,) = [r for r in filled.topic("  Comet ", minutes=60)]
    assert row_[1:] == ("bluesky", 6, 4, 2.0)
    filled.forget(now)
    with filled.db, filled.db.cursor() as cur:
        cur.execute("SELECT count(*) FROM topic_counts")
        assert cur.fetchone()[0] == 1


async def test_the_pipeline_saves_topics_and_mood(bus, filled):
    p = Pipeline(bus, filled, feeds={})
    now = time.time()
    for who in "ab":
        await p.emit(Event("bluesky", now - 200, "en", f"the comet is wonderful {who}", who=who))
    await p.flush()
    await p.drain(block_ms=10)
    assert [r[1:3] for r in filled.topic("comet")] == [("bluesky", 2)]
    with filled.db, filled.db.cursor() as cur:
        cur.execute("SELECT scored, positive FROM minute_mood")
        assert cur.fetchall() == [(2, 2)]


async def test_topics_are_kept_for_another_try_if_the_database_refuses(filled, monkeypatch):
    p = Pipeline(None, filled, feeds={})
    then = time.time() - 200
    p.topics.add([msg("comet one", "a", ts=then), msg("comet two", "b", ts=then)])
    real = filled.save_topics
    monkeypatch.setattr(filled, "save_topics", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError):
        await p.save_topics()
    monkeypatch.setattr(filled, "save_topics", real)
    await p.save_topics()
    with filled.db, filled.db.cursor() as cur:
        cur.execute("SELECT term, people FROM topic_counts WHERE term = 'comet'")
        assert cur.fetchall() == [("comet", 2)]


def test_the_cut_offs_for_positive_and_negative():
    assert (words.POSITIVE, words.NEGATIVE) == (0.05, -0.05)
    t = Topics()
    t.add([msg("comet is ok", "a"), msg("comet is a problem", "b")])            # mild feelings still count
    _, _, _, positive, negative = rows_of(t)[1]["comet"]
    assert (positive, negative) == (1, 1)


def test_one_capital_word_left_over_is_not_a_name():
    assert words.terms("news", "en", "Today Comet Today") == ["comet"]


def test_a_much_smaller_longer_name_does_not_replace_a_big_word():
    got = trends.rank([row("comet", 100, 0), row("comet halley", 20, 0)], LEARNT)
    assert sorted(t.term for t in got) == ["comet", "comet halley"]


async def test_stopping_saves_the_minute_in_progress(bus, filled):
    async def feed(position):
        now = time.time()
        for who in "ab":
            yield who, Event("bluesky", now, "en", f"comet {who}", who=who)
        await __import__("asyncio").sleep(3600)

    await Pipeline(bus, filled, feeds={"bluesky": feed}).run(seconds=0.8)
    assert [r[2] for r in filled.topic("comet")] == [2]


def test_a_filler_word_left_alone_by_trimming_is_dropped():
    assert words.terms("news", "en", "Today New Today comet") == ["comet"]


def test_a_big_word_stays_even_when_the_longer_name_ranks_above_it():
    got = trends.rank([row("new york", 20, 0), row("new york", 5, 0, "wikipedia"), row("york", 200, 0)], LEARNT)
    assert [t.term for t in got] == ["new york", "york"]
