"""Every post here is made up."""
from src import coherent
from src.alerts import Candidate
from src.events import Event
from src.bus import event_fields
from src.pipeline import Pipeline
from tests.conftest import T0
from tests.test_alerts import NOW, history, put

NOISE = [f"filler{chr(97 + i % 26)}{chr(97 + i // 26)} chatter" for i in range(200)]


def about(word, n, other="", share=0.0):
    """n different posts with the word; that share of them also have the other one."""
    own = [f"thing{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(n)]
    return [f"{word} {own[i]} " + (other if i < n * share else "") for i in range(n)]


def c(term, kind="spike", sources=("bluesky",), **detail):
    if kind == "spike":
        detail["sources"] = {s: {"mentions": 40, "times": 8} for s in sources}
    return Candidate(kind, term, 9.0, detail)


def test_which_alerts_are_checked():
    assert coherent.needs_check(c("comet")) and coherent.needs_check(c("comet", "mood", mood=-0.5, was=0.1))
    assert not coherent.needs_check(c("comet vey"))
    assert not coherent.needs_check(c("comet", sources=("bluesky", "news")))
    assert not coherent.needs_check(c("comet", also=["comet vey"]))
    assert not coherent.needs_check(c("comet", "watch")) and not coherent.needs_check(c("bluesky", "volume"))


def test_posts_about_one_thing_share_a_word():
    posts = about("comet", 40, "quillport", 0.5) + NOISE
    assert coherent.shared("comet", posts) == 0.5
    assert [x.term for x in coherent.keep([c("comet")], posts)] == ["comet"]


def test_a_word_among_ordinary_variety_is_dropped():
    posts = about("comet", 40, "quillport", 0.2) + NOISE
    assert coherent.shared("comet", posts) == 0.2 and coherent.keep([c("comet")], posts) == []


def test_a_word_that_is_everywhere_is_not_something_shared():
    posts = about("comet", 40, "weather", 0.9) + ["weather today"] * 300
    assert coherent.shared("comet", posts) == 0


def test_too_few_posts_to_judge_leaves_the_alert():
    posts = about("comet", coherent.LEAST - 1) + NOISE
    assert coherent.shared("comet", posts) is None and coherent.keep([c("comet")], posts)
    assert coherent.keep([c("comet")], [])


def test_copies_of_one_post_count_once():
    assert coherent.shared("comet", ["comet quillport"] * 50 + NOISE) is None


async def test_only_posts_of_that_time_from_bluesky_are_read(bus):
    await bus.publish([event_fields(e) for e in (
        Event("bluesky", T0 - 2000, "en", "too old"), Event("bluesky", T0 - 10, "en", "in time"), Event("bluesky", T0 + 5, "en", "too new"),
        Event("news", T0 - 10, "en", "a headline"), Event("bluesky", T0 - 5, "en", "something nsfw"))])
    assert await bus.posts(T0 - 900, T0) == ["in time"]


async def test_the_check_drops_the_scattered_word_and_keeps_the_happening(bus, store):
    history(store, weather=(6, 0.0))
    for ago in range(2, 8):
        put(store, ago, comet=(12, 0.0), meanwhile=(12, 0.0))
    texts = about("comet", 40, "quillport", 0.6) + about("meanwhile", 40) + NOISE
    await bus.publish([event_fields(Event("bluesky", NOW - 100, "en", t)) for t in texts])
    opened = await Pipeline(bus, store, feeds={}).check(NOW)
    assert [x.term for _, x in opened] == ["comet"]
