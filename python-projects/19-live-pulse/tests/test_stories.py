"""All subjects, headlines and counts here are made up."""
import asyncio

import pytest

from src import alerts, stories
from src.alerts import Candidate
from src.events import Event
from src.pipeline import Pipeline
from src.stories import Mention
from tests.test_alerts import NOW, put

LEARNT = {"bluesky": (30.0, 300.0)}


def find(*mentions, covered=LEARNT):
    return {c.term: c.detail["sources"] for c in stories.find(list(mentions), covered)}


def news(term, now=1, first=600.0):
    return Mention("news", term, now, first=first)


def wiki(term, now=3, first=60.0):
    return Mention("wikipedia", term, now, first=first)


def sky(term, now=40, before=100):          # usual: 10 in 30 minutes
    return Mention("bluesky", term, now, before)


def test_a_name_in_two_sources_is_a_story_with_each_ones_numbers():
    got = find(news("ada stone"), wiki("ada stone"), sky("ada stone", now=40))
    assert got == {"ada stone": {"news": {"mentions": 1, "first": 600.0}, "wikipedia": {"mentions": 3, "first": 60.0},
                                 "bluesky": {"mentions": 40, "times": 4.0}}}


def test_one_source_is_never_a_story():
    assert find(news("ada stone", now=5), sky("comet tail")) == {}


def test_what_each_source_needs_to_count():
    assert find(news("ada stone"), wiki("ada stone", now=2)) == {}
    assert find(news("ada stone"), sky("ada stone", now=19)) == {}                    # not twice usual
    assert find(news("ada stone"), sky("ada stone", now=20))
    assert find(news("ada stone"), sky("ada stone", now=14, before=0)) == {}          # too few people
    assert find(news("ada stone"), sky("ada stone", now=15, before=0))["ada stone"]["bluesky"]["times"] == 3.0
    assert find(news("ada stone"), sky("ada stone"), covered={"bluesky": (30.0, 29.0)}) == {}    # still learning
    assert find(news("ada stone"), sky("ada stone"), covered={}) == {}
    assert find(news("ada stone"), wiki("ada stone"), covered={})                     # these two need no history


def test_one_ordinary_word_needs_more_than_turning_up_twice():
    assert find(news("call"), sky("call", now=29)) == {}                              # 2.9x
    assert find(news("call"), sky("call", now=30))
    assert find(news("call"), wiki("call")) == {}
    assert find(news("call", now=2), wiki("call"))
    assert find(news("call", now=2), Mention("webhook", "call", 4)) == {}


def test_three_sources_rank_above_two():
    got = stories.find([news("ada stone"), wiki("ada stone"), news("bo reed"), wiki("bo reed"), sky("bo reed", now=30),
                        news("cy vale"), sky("cy vale", now=4000)], LEARNT)
    assert [c.term for c in sorted(got, key=lambda c: -c.score)] == ["bo reed", "cy vale", "ada stone"]


def story(term, *sources):
    return Candidate("story", term, len(sources) * 1000, {"sources": {s: {"mentions": 5, "first": 0.0, "times": 3.0} for s in sources}})


def test_names_in_one_headline_or_one_inside_another_are_one_story():
    heads = ["Ada Stone visits Quillport", "Comet Vey seen again", "Nothing about them"]
    got = stories.group([story("quillport", "news", "bluesky"), story("ada stone", "news", "wikipedia", "bluesky"),
                         story("stone", "news", "wikipedia"), story("comet vey", "news", "wikipedia"),
                         story("port", "news", "wikipedia")], heads)
    by = {c.term: c for c in got}
    assert sorted(by) == ["ada stone", "comet vey", "port"]                 # "port" is only part of a word
    assert sorted(by["ada stone"].detail["also"]) == ["quillport", "stone"]
    assert by["ada stone"].detail["headlines"] == ["Ada Stone visits Quillport"]
    assert by["comet vey"].detail["headlines"] == ["Comet Vey seen again"] and by["port"].detail["headlines"] == []


def test_a_story_gains_the_sources_only_its_other_name_has():
    (c,) = stories.group([story("ada stone", "news", "wikipedia"), story("stone", "news", "bluesky")], [])
    assert sorted(c.detail["sources"]) == ["bluesky", "news", "wikipedia"] and c.detail["also"] == ["stone"]


def test_the_story_in_words():
    detail = {"sources": {"news": {"mentions": 1, "first": 3600.0 * 10}, "wikipedia": {"mentions": 7, "first": 3600.0 * 9 + 300},
                          "bluesky": {"mentions": 40, "times": 4.0}}, "also": ["stone"]}
    assert alerts.sentence("story", "ada stone", detail) == (
        '"ada stone" is in 3 places: the news (1 headline, from 10:00 UTC), Wikipedia (7 edits, from 09:05 UTC), '
        'Bluesky (40 people, 4x usual) (also "stone")')


# ---- with the database -----------------------------------------------------------------------------------------------

def seed(store):
    for ago in range(32, 92):                                  # an hour of ordinary Bluesky
        put(store, ago, **({"stone": (1, 0.0)} if ago % 6 == 0 else {}))
    for ago in range(2, 32):
        put(store, ago, **({"stone": (20, 0.0)} if ago < 4 else {}))
    put(store, 10, source="wikipedia", events=1, **{"stone": (3, 0.0)})
    put(store, 170, source="news", events=1, **{"stone": (1, 0.0)})


def test_the_database_side_uses_each_sources_own_window(store):
    seed(store)
    (c,) = store.story_candidates(NOW)
    assert c.term == "stone"
    assert c.detail["sources"] == {"bluesky": {"mentions": 40, "times": 8.0}, "news": {"mentions": 1, "first": float(NOW - 170 * 60)},
                                   "wikipedia": {"mentions": 3, "first": float(NOW - 600)}}


def test_talk_from_earlier_is_what_usual_means(store):
    for ago in range(32, 92):
        put(store, ago, stone=(10, 0.0))                        # 300 in 30 minutes, every 30 minutes
    for ago in range(2, 32):
        put(store, ago, stone=(12, 0.0))
    put(store, 10, source="news", events=1, stone=(1, 0.0))
    assert store.story_candidates(NOW) == []


def test_old_headlines_old_edits_and_unfinished_minutes_do_not_count(store):
    for ago in range(2, 32):
        put(store, ago)
    put(store, 40, source="wikipedia", events=1, **{"ada stone": (5, 0.0)})
    put(store, 10, source="news", events=1, **{"ada stone": (1, 0.0)})
    put(store, 200, source="news", events=1, **{"bo reed": (1, 0.0)})
    put(store, 10, source="wikipedia", events=1, **{"bo reed": (5, 0.0)})
    put(store, 0, source="wikipedia", events=1, **{"comet vey": (5, 0.0)})
    put(store, 5, source="news", events=1, **{"comet vey": (1, 0.0)})
    assert store.story_candidates(NOW) == []


async def test_headlines_are_kept_apart_and_old_ones_dropped(bus):
    await bus.keep_headlines([])
    await bus.keep_headlines([(1000.0, "old one")])
    await bus.keep_headlines([(30_000.0, "newer"), (30_100.0, "newest")])
    assert await bus.headlines(0) == ["newest", "newer"] and await bus.headlines(30_050) == ["newest"]


async def test_a_check_records_a_story_with_its_headline_and_keeps_it_as_one(bus, store):
    seed(store)
    await bus.keep_headlines([(NOW - 170 * 60, "Stone falls in Quillport")])
    said = []
    p = Pipeline(bus, store, feeds={}, announce=said.append)
    opened = [c for _, c in await p.check(NOW) if c.kind == "story"]
    assert [c.detail["headlines"] for c in opened] == [["Stone falls in Quillport"]]
    assert any(line.startswith('"stone" is in 3 places') for line in said)
    assert not [c for _, c in await p.check(NOW + 30) if c.kind == "story"]
    assert [r[3] for r in store.alert_list(kind="story")] == ["stone"] and len(store.alert_list()) >= 1


async def test_headlines_reach_their_store_from_the_stream(bus, store):
    import time
    p = Pipeline(bus, store, feeds={})
    await p.emit(Event("news", time.time() - 10, "en", "Comet Vey seen again", origin="bbc"))
    await p.emit(Event("bluesky", time.time() - 10, "en", "not a headline", who="a"))
    await p.flush()
    await p.drain(block_ms=10)
    assert await bus.headlines(0) == ["Comet Vey seen again"]
