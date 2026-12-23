"""Words the rule planner learned after the first held-out questions showed it did not know them."""
from datetime import date

import pytest

from src.planner import RulePlanner
from src.planner import facts as F
from src.planner.evaluate import CITIES

TODAY = date(2026, 12, 21)
P = RulePlanner(CITIES, today=TODAY)


def steps(q):
    r = P.plan_sync(q)
    assert r.status == "plan", (q, r.status, r.message)
    return [(s.name, s.args) for s in r.plan.steps]


# ---- flights --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ["I need a plane from Madrid to London on 2027-06-12", "Look up planes from Madrid to London on 2027-06-12",
                               "airplane Madrid to London 2027-06-12", "aeroplane Madrid to London 2027-06-12", "air tickets Madrid to London 2027-06-12", "Any airline tickets Madrid to London 2027-06-12",
                               "Cheapest airfares Madrid to London 2027-06-12", "flight tickets from Madrid to London on 2027-06-12",
                               "plane tickets Madrid to London 2027-06-12"])
def test_every_word_for_a_flight_gives_a_flight_search(q):
    assert steps(q) == [("flight.search", {"origin": "Madrid", "destination": "London", "date": "2027-06-12"})]


def test_plan_is_still_not_plane():
    names = [n for n, _ in steps("Plan a weekend in Lisbon")]
    assert "flight.search" not in names and set(names) == {"weather.forecast", "hotel.search", "events.list"}


# ---- hotels, weather, events ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("word", ["an inn", "a motel", "a guesthouse", "a bnb"])
def test_more_words_for_a_place_to_sleep(word):
    assert [n for n, _ in steps(f"Is there {word} in Porto from 2027-06-18 for 2 nights?")] == ["hotel.search"]


@pytest.mark.parametrize("word", ["windy", "chilly", "cloudy", "stormy", "storm", "freezing", "humid", "drizzle", "showers", "frosty", "frost", "sunshine"])
def test_more_words_for_the_weather(word):
    assert steps(f"Will it be {word} in Madrid on 2027-03-18?") == [("weather.forecast", {"city": "Madrid", "date": "2027-03-18"})]


@pytest.mark.parametrize("q", ["Anything on in Lisbon this weekend?", "anything happening in Lisbon this weekend", "something to do in Lisbon this weekend",
                               "Any gigs in Lisbon this weekend?", "exhibitions in Lisbon this weekend", "Something on in Lisbon this weekend"])
def test_anything_on_asks_for_events_not_a_whole_trip(q):
    assert steps(q) == [("events.list", {"city": "Lisbon", "date_from": "2026-12-25", "date_to": "2026-12-27"})]


def test_a_weekend_with_no_other_word_is_still_a_trip():
    assert {n for n, _ in steps("A weekend in Lisbon")} == {"weather.forecast", "hotel.search", "events.list"}


# ---- money ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q,expected", [
    ("How many francs is 200 pounds?", (200, "GBP", "CHF")), ("How many pounds is 300 euros?", (300, "EUR", "GBP")),
    ("how many dollars is 500 yen", (500, "JPY", "USD")), ("How much yen is 20 dollars?", (20, "USD", "JPY")),
    ("how many euros in 80 swiss francs", (80, "CHF", "EUR")), ("How many euros are 50 USD", (50, "USD", "EUR")), ("how many yen for 20 dollars", (20, "USD", "JPY")),
    ("how many euros is USD 50", (50, "USD", "EUR")), ("how many euros is £30", (30, "GBP", "EUR")),
    ("Change 75 euros into Swiss francs", (75, "EUR", "CHF")), ("What is 90 Swiss francs in euros?", (90, "CHF", "EUR")),
    ("50 USD in INR", (50, "USD", "INR")), ("Convert 2000 JPY to USD", (2000, "JPY", "USD")), ("40 euros in rupees", (40, "EUR", "INR")),
    ("100 sterling in dollars", (100, "GBP", "USD")), ("20 quid to euros", (20, "GBP", "EUR")),
])
def test_conversions_in_more_shapes(q, expected):
    assert F.parse_conversion(q) == expected
    assert steps(q) == [("currency.convert", {"amount": expected[0], "from": expected[1], "to": expected[2]})]


def test_conversions_that_are_not_conversions():
    assert F.parse_conversion("how many francs is a pound") is None            # no amount
    assert F.parse_conversion("how many pounds is 300 pounds") is None          # same currency
    assert F.parse_conversion("how many days is 3 weeks") is None


def test_currency_names_ignore_case_and_spacing():
    assert [F.currency_code(x) for x in ("Swiss  Francs", "swiss franc", "CHF", "Sterling", "QUID", "rupees")] == ["CHF", "CHF", "CHF", "GBP", "GBP", "INR"]
    assert F.currency_code("swiss") is None


def test_a_currency_code_after_in_is_not_a_place_but_a_real_unknown_city_still_is():
    assert F.unknown_places("What is 50 USD in INR", CITIES) == []
    assert F.unknown_places("What is 50 USD in Swiss Francs", CITIES) == []
    assert F.unknown_places("Hotels in Atlantis", CITIES) == ["Atlantis"]
    assert P.plan_sync("What's the weather in Tokyo?").status == "refused"


def test_the_display_currency_and_budget_words_still_work():
    r = steps("Plan a weekend in Paris under 400 euros, show prices in swiss francs")
    assert r[-1][0] == "currency.convert" and r[-1][1]["to"] == "CHF"
