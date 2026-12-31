"""Alerts made of one wording over and over are labelled. Every post here is made up."""
from src import alerts, copies
from src.pipeline import Pipeline
from src.web import Reader

from .conftest import T0 as NOW

TOWNS = "ashford brill corby derwent elmton farley gorse hatton ilkley jarrow kelby lorne".split()


def bulletins(n=12):
    return [f"{TOWNS[i % len(TOWNS)]} climate report: high {i + 30} low {i} rain 0.0 https://wx.example/{i}" for i in range(n)]


def talk(n=12):
    return [f"the climate debate {TOWNS[i % len(TOWNS)]} raised {w} questions"
            for i, w in enumerate("sharp awkward new old odd big fair hard odder late early daft".split()[:n])]


def spike(term, sources=("bluesky",)):
    return alerts.Candidate("spike", term, 9.0, {"sources": {s: {"mentions": 30, "times": 5.0, "usual": 6.0} for s in sources}})


def test_one_form_with_the_town_and_numbers_changed_is_copies():
    assert copies.share("climate", bulletins()) == 1.0


def test_people_saying_different_things_are_not():
    posts = [f"climate {a} {b} {c}" for a, b, c in zip(TOWNS, TOWNS[4:] + TOWNS[:4], TOWNS[7:] + TOWNS[:7])]
    assert copies.share("climate", [p + f" {TOWNS[i]}{TOWNS[i]}" for i, p in enumerate(posts)]) == 0.0


def test_the_very_same_post_again_and_again_is_copies():
    assert copies.share("climate", ["climate sale today"] * 12) == 1.0


def test_one_copy_alone_does_not_count():
    pairs = [f"climate {t}{t} {t}{t}{t}" for t in TOWNS[:6]] * 2
    assert copies.share("climate", pairs) == 0.0


def test_too_few_posts_say_nothing():
    assert copies.share("climate", bulletins(copies.LEAST - 1)) is None
    assert copies.share("climate", ["a climatex note"] * 20) is None


def test_only_an_alert_that_is_mostly_copies_is_marked():
    found = [spike("climate"), spike("debate"), spike("climate", ("wikipedia",)),
             alerts.Candidate("mood", "climate", 9.0, {"source": "bluesky", "was": 0.0, "mood": 0.5, "mentions": 30}),
             alerts.Candidate("story", "climate", 9.0, {"sources": {"bluesky": {"mentions": 30, "times": 5.0}}})]
    copies.mark(found, bulletins() + talk())
    copies.mark(found[1:2], talk())
    assert [c.detail.get("copied") for c in found] == [0.5, None, None, 0.5, None]


def test_the_sentence_says_so():
    c = spike("climate")
    plain = alerts.sentence(c.kind, c.term, c.detail)
    assert alerts.sentence(c.kind, c.term, c.detail | {"copied": 0.9}) == plain + " [mostly the same wording]"


def test_the_dashboard_lists_copied_entries_last_but_keeps_them(store):
    marked = spike("climate")
    marked.detail["copied"] = 0.9
    store.raise_alerts(NOW, [spike("comet")])
    store.raise_alerts(NOW + 30, [spike("comet"), marked])                # the newer one would head the list
    reader = Reader.__new__(Reader)
    reader.use, reader.clock, reader.forecasts = lambda read: read(store), lambda: NOW + 60, lambda now: []
    assert [e["text"].split()[0] for e in reader.snapshot()["alerts"]] == ['"comet"', '"climate"']


def test_an_entry_with_any_alert_of_its_own_wording_stays_in_place(store):
    marked = spike("climate")
    marked.detail["copied"] = 0.9
    ids = [i for i, _ in store.raise_alerts(NOW, [spike("comet")])]
    ids += [i for i, _ in store.raise_alerts(NOW + 30, [spike("comet"), spike("strike"), marked])]
    store.join({ids[2]: ids[1]})                                          # climate with strike
    reader = Reader.__new__(Reader)
    reader.use, reader.clock, reader.forecasts = lambda read: read(store), lambda: NOW + 60, lambda now: []
    assert [e["text"].split()[0] for e in reader.snapshot()["alerts"]][-1] == '"comet"'


def test_links_do_not_make_copies_look_different():
    links = [f"climate sale https://{t}{t}.example/{t}{t}{t}" for t in TOWNS]
    assert copies.share("climate", links) == 1.0


def test_the_word_inside_another_word_is_not_counted():
    assert copies.share("climate", ["microclimate sale today"] * 12) is None


def test_mood_from_another_source_is_not_judged():
    mood = alerts.Candidate("mood", "climate", 9.0, {"source": "news", "was": 0.0, "mood": 0.5, "mentions": 30})
    copies.mark([mood], bulletins())
    assert "copied" not in mood.detail


async def test_the_recorder_labels_what_it_saves(store, monkeypatch):
    class Bus:
        async def posts(self, since, until):
            return bulletins() + [f"ordinary remark number {i}" for i in range(200)]    # so the word stands out

        async def headlines(self, since):
            return []

    pipeline = Pipeline.__new__(Pipeline)
    pipeline.store, pipeline.bus, pipeline.announce, pipeline.explain = store, Bus(), None, None
    monkeypatch.setattr(store, "candidates", lambda now: [spike("climate")])
    for at in (NOW, NOW + 30):                                            # the second save must keep the label
        await pipeline.check(at)
        (row,) = store.alerts_at(at)
        assert row[4]["copied"] == 1.0
