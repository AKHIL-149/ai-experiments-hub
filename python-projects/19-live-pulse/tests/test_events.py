import json

import pytest

from src.events import MAX_TEXT, Event, parse_bluesky, parse_wikipedia
from src.sources import read_bluesky, read_sse

from .conftest import T0, post, sse, wiki


def test_a_human_article_edit_is_kept_without_the_editor():
    e = parse_wikipedia(wiki())
    assert e == Event("wikipedia", float(T0), "en", "Example page")
    assert "SomeEditor" not in repr(e)


def test_a_new_article_on_another_wikipedia_is_kept():
    assert parse_wikipedia(wiki(type="new", meta={"domain": "pt.wikipedia.org"})).lang == "pt"


@pytest.mark.parametrize("over", [
    {"bot": True}, {"namespace": 1}, {"type": "log"}, {"type": "categorize"}, {"meta": {"domain": "www.wikidata.org"}},
    {"meta": {"domain": "canary"}}, {"meta": {"domain": "en.wikipedia.org.example.com"}}, {"meta": None},
    {"title": ""}, {"title": None}, {"timestamp": None}, {"timestamp": "today"},
])
def test_what_is_left_out_of_wikipedia(over):
    assert parse_wikipedia(wiki(**over)) is None


def test_a_post_is_kept_without_the_account():
    e = parse_bluesky(post("two\n lines"))
    assert e == Event("bluesky", float(T0), "en", "two lines")
    assert "did:plc" not in repr(e)


def test_the_time_is_the_servers_not_the_posts():
    p = post()
    p["commit"]["record"]["createdAt"] = "1999-01-01T00:00:00Z"
    assert parse_bluesky(p).ts == T0


@pytest.mark.parametrize("langs,expected", [(["en-GB"], "en"), (["PT"], "pt"), ([], "?"), (None, "?"), ("en", "?"), ([5], "?"), ([""], "?")])
def test_language(langs, expected):
    p = post()
    p["commit"]["record"]["langs"] = langs
    assert parse_bluesky(p).lang == expected


@pytest.mark.parametrize("change", [
    lambda p: p.update(kind="identity"), lambda p: p["commit"].update(operation="delete"), lambda p: p["commit"].update(operation="update"),
    lambda p: p["commit"].update(collection="app.bsky.feed.like"), lambda p: p["commit"].update(record={}),
    lambda p: p["commit"]["record"].update(text="   "), lambda p: p["commit"]["record"].update(text=7), lambda p: p.pop("time_us"),
])
def test_what_is_left_out_of_bluesky(change):
    p = post()
    change(p)
    assert parse_bluesky(p) is None


def test_long_text_is_cut():
    assert len(parse_bluesky(post("x" * 2000)).text) == MAX_TEXT == 500
    assert len(parse_wikipedia(wiki(title="y" * 2000)).text) == MAX_TEXT


async def lines(seq):
    for line in seq:
        yield line


async def test_server_sent_events_carry_their_position():
    raw = [": comment", "event: message", *sse("p1", wiki()), *sse("p2", wiki(bot=True)), "id: p3", "data: not json", "", *sse("p4", [1])]
    got = [(i, e.text if e else None) async for i, e in read_sse(lines(raw))]
    assert got == [("p1", "Example page"), ("p2", None), ("p3", None), ("p4", None)]


async def test_data_split_over_two_lines():
    body = json.dumps(wiki(), indent=0).split("\n", 1)
    got = [e async for _, e in read_sse(lines(["id: a", "data: " + body[0], "data: " + body[1].replace("\n", ""), ""]))]
    assert got[0].text == "Example page"


def test_bluesky_positions_and_the_repeat_after_resuming():
    first = read_bluesky(json.dumps(post(t=100)), None)
    assert first[0] == "100" and first[1].text == "hello there"
    assert read_bluesky(json.dumps(post(t=100)), "100") is None          # already seen
    assert read_bluesky(json.dumps(post(t=99)), "100") is None
    assert read_bluesky(json.dumps(post(t=101)), "100")[0] == "101"


@pytest.mark.parametrize("message", ["not json", "[1]", '{"kind": "commit"}'])
def test_junk_from_bluesky_does_no_harm(message):
    assert read_bluesky(message, "5") == (None, None)
