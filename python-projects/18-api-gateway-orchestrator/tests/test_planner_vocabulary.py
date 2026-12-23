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


# ---- dates that have already gone ------------------------------------------------------------------------------------

@pytest.mark.parametrize("phrase", ["last Monday", "last Tuesday", "last Wednesday", "last Thursday", "last Friday", "last Saturday", "last Sunday",
                                    "last week", "last weekend", "last month", "last year", "last March", "last May", "last december",
                                    "previous Friday", "this past Sunday", "3 days ago", "a day ago", "an year ago", "one week ago",
                                    "two weeks ago", "three months ago", "a few days ago", "a couple of weeks ago"])
def test_a_past_phrase_is_refused_and_named(phrase):
    r = P.plan_sync(f"Hotels in Lisbon for {phrase}")
    assert r.status == "refused" and f"'{phrase.lower()}' has already passed" in r.message, r.message


def test_a_past_phrase_with_of_something_that_is_not_a_month_is_still_past():
    assert F.parse_dates("weather last week of all places", TODAY).past
    assert F.parse_dates("what was on last week in Rome", TODAY).past


@pytest.mark.parametrize("text", ["the last week of June", "last Friday of January", "last weekend of May", "last Sunday in March",
                                  "last week of next month", "last week of the month", "last Friday of the year", "the last weekend",
                                  "for the last 3 days", "the last flight", "last minute deals", "3 days from now"])
def test_things_that_only_look_past_are_not(text):
    assert not F.parse_dates(f"Weather in Rome {text}", TODAY).past


@pytest.mark.parametrize("q,expected", [
    ("I missed it last week, what is on in Berlin tomorrow?", "2026-12-22"),
    ("Like last year, weather in Berlin on 2027-03-04", "2027-03-04"),
    ("Last week was wet. Weather in Berlin on Friday?", "2026-12-25"),
])
def test_a_later_date_in_the_same_question_wins(q, expected):
    assert F.parse_dates(q, TODAY).first.isoformat() == expected


def test_the_old_past_words_still_give_their_date():
    r = P.plan_sync("What was the weather in Rome yesterday?")
    assert r.status == "refused" and "2026-12-20 has already passed" in r.message


def test_the_model_planner_refuses_the_past_without_asking_the_model():
    import asyncio

    from src.planner.llm import LLMPlanner

    async def chat(messages, tools):
        raise AssertionError("the model was asked")

    planner = LLMPlanner.__new__(LLMPlanner)
    planner.cities, planner.chat, planner.today = CITIES, chat, TODAY
    r = asyncio.run(planner.plan("Hotels in Lisbon for last Tuesday"))
    assert r.status == "refused" and "'last tuesday' has already passed" in r.message


# ---- "the last Friday of January", and a month with no day -----------------------------------------------------------

@pytest.mark.parametrize("phrase,first,last", [
    ("the first Monday of March", "2027-03-01", "2027-03-01"), ("the 1st Monday of March", "2027-03-01", "2027-03-01"),
    ("the second Friday in April", "2027-04-09", "2027-04-09"), ("the 2nd Friday in April", "2027-04-09", "2027-04-09"),
    ("the third Sunday of June", "2027-06-20", "2027-06-20"), ("the 3rd Sunday of June", "2027-06-20", "2027-06-20"),
    ("the fourth Thursday of November", "2027-11-25", "2027-11-25"), ("the 4th Thursday of November", "2027-11-25", "2027-11-25"),
    ("the last Friday of January", "2027-01-29", "2027-01-29"), ("the last Friday of Jan 2028", "2028-01-28", "2028-01-28"),
    ("the last day of February", "2027-02-28", "2027-02-28"), ("the last day of February 2028", "2028-02-29", "2028-02-29"),
    ("the final day of April", "2027-04-30", "2027-04-30"), ("the first day of May", "2027-05-01", "2027-05-01"),
    ("the second day of May", "2027-05-02", "2027-05-02"),
    ("the last weekend of May", "2027-05-28", "2027-05-30"), ("the first weekend in July", "2027-07-02", "2027-07-04"),
    ("the last weekend of October", "2027-10-29", "2027-10-31"),       # 31 October 2027 is a Sunday
    ("the last weekend of July 2027", "2027-07-23", "2027-07-25"),     # 31 July is a Saturday whose Sunday is in August
    ("the first week of September", "2027-09-01", "2027-09-07"), ("the second week of September", "2027-09-08", "2027-09-14"),
    ("the last week of October", "2027-10-25", "2027-10-31"),
    ("the last Friday of December", "2026-12-25", "2026-12-25"),       # still ahead this year
    ("the first Monday of December", "2027-12-06", "2027-12-06"),      # gone this year, so next year's
    ("the last Friday of this month", "2026-12-25", "2026-12-25"), ("the last Friday of the month", "2026-12-25", "2026-12-25"),
    ("the first Tuesday of next month", "2027-01-05", "2027-01-05"),
    ("the last week of this month", "2026-12-25", "2026-12-31"),
])
def test_a_day_described_by_its_place_in_a_month(phrase, first, last):
    d = F.parse_dates(f"Weather in Rome on {phrase}", TODAY)
    assert (d.first.isoformat(), d.last.isoformat(), d.past, d.exact) == (first, last, False, True)
    assert any(first in n for n in d.notes), d.notes


def test_next_month_in_december_and_in_other_months():
    assert F.parse_dates("first Monday of next month", date(2027, 3, 10)).first == date(2027, 4, 5)
    assert F.parse_dates("first Monday of this month", date(2027, 3, 1)).first == date(2027, 3, 1)


def test_a_part_gone_week_starts_today():
    d = F.parse_dates("the last week of December", date(2026, 12, 28))
    assert (d.first.isoformat(), d.last.isoformat()) == ("2026-12-28", "2026-12-31")


@pytest.mark.parametrize("q", ["the last Friday of January 2026", "the first Monday of this month"])
def test_a_described_day_that_has_gone_is_refused(q):
    r = P.plan_sync(f"Weather in Paris on {q}")
    assert r.status == "refused" and "has already passed" in r.message


def test_a_weekend_of_a_month_is_two_nights():
    assert steps("Hotels in Rome the first weekend in July") == [("hotel.search", {"city": "Rome", "start_date": "2027-07-02", "nights": 2})]


@pytest.mark.parametrize("q,month", [
    ("in February", "February"), ("sometime in June", "June"), ("in mid-August", "August"), ("at the end of September", "September"),
    ("in January", "January"), ("in April", "April"), ("in July", "July"), ("in October", "October"), ("in November", "November"),
    ("in December", "December"), ("in May", "May"), ("in March", "March"), ("early May", "May"), ("late March", "March"),
    ("mid May", "May"), ("mid-May", "May"), ("mid-March", "March"), ("during March", "March"), ("end of May", "May"), ("start of March", "March"), ("next month", "next month"),
    ("this month", "this month"),
])
def test_a_month_without_a_day_is_asked_about(q, month):
    r = P.plan_sync(f"Weather in Rome {q}?")
    assert r.status == "clarify" and f"Which date in {month} do you mean" in r.message, (r.status, r.message)


@pytest.mark.parametrize("q", ["May I see the weather in Rome tomorrow?", "Weather for the march in Lisbon tomorrow"])
def test_may_and_march_as_ordinary_words_are_not_months(q):
    assert F.vague_month(q) is None


def test_a_month_does_not_matter_when_no_date_is_needed():
    assert P.plan_sync("Exchange rates in January").status == "plan"


def test_the_model_planner_is_told_the_right_day():
    from src.planner.llm import grounding_problems
    from src.planner.plan import Plan, Step

    def problems(day, q="Weather in Rome on the last Friday of January"):
        return grounding_problems(Plan(question=q, steps=[Step("s1", "weather.forecast", {"city": "Rome", "date": day}, "")]), q, CITIES, TODAY)

    assert problems("2027-01-29") == []
    for wrong in ("2027-01-28", "2027-01-30"):
        assert "The question means 2027-01-29. Use that" in problems(wrong)[0]
    weekend = "Events in Rome the first weekend in July"
    assert problems("2027-07-04", "Weather in Rome the first weekend in July") == []
    assert "2027-07-02 to 2027-07-04" in problems("2027-07-09", "Weather in Rome the first weekend in July")[0]


def test_a_weekend_of_a_month_already_under_way_keeps_its_two_nights():
    saturday = date(2026, 12, 26)
    d = F.parse_dates("the last weekend of December", saturday)
    assert (d.first.isoformat(), d.last.isoformat(), d.weekend) == ("2026-12-26", "2026-12-27", True)
    assert F.parse_nights("hotels the last weekend of December", d)[0] == 2


# ---- "rained", "bed", and weather that has already happened -----------------------------------------------------------

@pytest.mark.parametrize("word", ["rains", "rained", "snows", "snowed", "snowy"])
def test_more_forms_of_rain_and_snow(word):
    assert steps(f"Will the march in Lisbon be {word} on tomorrow?") == [("weather.forecast", {"city": "Lisbon", "date": "2026-12-22"})]


@pytest.mark.parametrize("word", ["a bed", "two beds"])
def test_a_bed_is_a_place_to_stay(word):
    assert [n for n, _ in steps(f"Need {word} in Berlin on 2027-04-14 for 1 night")] == ["hotel.search"]


@pytest.mark.parametrize("when", ["before bed", "when I go to bed", "while I am in bed"])
def test_going_to_bed_is_not_a_hotel_search(when):
    assert [n for n, _ in steps(f"Weather in Berlin tomorrow {when}")] == ["weather.forecast"]


@pytest.mark.parametrize("q", ["Has it rained in Rome?", "Did it rain in Rome?", "Had it snowed in Rome?", "Was it raining in Rome?",
                               "Has it been raining in Rome?", "Did it snow in Rome?", "Was it snowing in Rome?"])
def test_weather_that_already_happened_is_not_answered_with_a_forecast(q):
    r = P.plan_sync(q)
    assert r.status == "refused" and "no record of past weather" in r.message, (r.status, r.message)


def test_a_date_in_the_question_wins_over_the_past_form():
    assert steps("Has it rained in Rome today?") == [("weather.forecast", {"city": "Rome", "date": "2026-12-21"})]
    assert steps("Was it raining last time? How about Rome tomorrow") == [("weather.forecast", {"city": "Rome", "date": "2026-12-22"})]
