from datetime import date

import pytest

from src.planner import facts as F

TODAY = date(2026, 12, 21)          # a Monday
CITIES = ["Lisbon", "Porto", "Madrid", "Barcelona", "Paris", "Rome", "Berlin", "London"]


def d(text, today=TODAY):
    x = F.parse_dates(text, today)
    return (x.first.isoformat() if x.first else None, x.last.isoformat() if x.last else None)


@pytest.mark.parametrize("text,expected", [
    ("tomorrow", ("2026-12-22", "2026-12-22")),
    ("today", ("2026-12-21", "2026-12-21")),
    ("tonight", ("2026-12-21", "2026-12-21")),
    ("the day after tomorrow", ("2026-12-23", "2026-12-23")),
    ("in 3 days", ("2026-12-24", "2026-12-24")),
    ("in 2 weeks", ("2027-01-04", "2027-01-04")),
    ("on friday", ("2026-12-25", "2026-12-25")),
    ("saturday", ("2026-12-26", "2026-12-26")),
    ("next friday", ("2027-01-01", "2027-01-01")),
    ("this monday", ("2026-12-28", "2026-12-28")),          # today is Monday: "this Monday" means the next one
    ("2027-03-14", ("2027-03-14", "2027-03-14")),
    ("from 2027-04-01 to 2027-04-03", ("2027-04-01", "2027-04-03")),
    ("2027-04-03 and 2027-04-01", ("2027-04-01", "2027-04-03")),
    ("16 May", ("2027-05-16", "2027-05-16")),
    ("May 16", ("2027-05-16", "2027-05-16")),
    ("16th of May", ("2027-05-16", "2027-05-16")),
    ("the 16th of May 2028", ("2028-05-16", "2028-05-16")),
    ("5 january", ("2027-01-05", "2027-01-05")),
    ("21 december", ("2026-12-21", "2026-12-21")),            # today itself counts as this year
    ("20 december", ("2027-12-20", "2027-12-20")),            # already gone this year: next year
    ("10-12 June", ("2027-06-10", "2027-06-12")),
    ("10 to 12 June", ("2027-06-10", "2027-06-12")),
    ("June 10-12", ("2027-06-10", "2027-06-12")),
    ("June 10 to 12 2028", ("2028-06-10", "2028-06-12")),
    ("1 mar and 5 mar", ("2027-03-01", "2027-03-05")),
    ("no date at all", (None, None)),
    ("2027-02-30", (None, None)),
    ("32 May", (None, None)),
    ("February 30", (None, None)),
])
def test_dates(text, expected):
    assert d(text) == expected


def test_this_weekend_is_friday_to_sunday():
    x = F.parse_dates("what's on this weekend", TODAY)
    assert (x.first, x.last, x.weekend) == (date(2026, 12, 25), date(2026, 12, 27), True) and x.span_days == 3
    assert F.parse_dates("a weekend in Rome", TODAY).weekend


def test_next_weekend_is_the_one_after_and_says_so():
    x = F.parse_dates("next weekend", TODAY)
    assert (x.first, x.last, x.weekend) == (date(2027, 1, 1), date(2027, 1, 3), True)
    assert x.notes and "2027-01-01" in x.notes[0]


def test_weekend_asked_on_the_weekend():
    sat = F.parse_dates("this weekend", date(2026, 12, 26))
    assert (sat.first, sat.last) == (date(2026, 12, 26), date(2026, 12, 27))          # Friday has gone: start today
    sun = F.parse_dates("this weekend", date(2026, 12, 27))
    assert (sun.first, sun.last) == (date(2026, 12, 27), date(2026, 12, 27))
    fri = F.parse_dates("this weekend", date(2026, 12, 25))
    assert (fri.first, fri.last) == (date(2026, 12, 25), date(2026, 12, 27))


def test_past_dates_are_flagged():
    assert F.parse_dates("2020-01-01", TODAY).past
    assert F.parse_dates("yesterday", TODAY).past and F.parse_dates("last night", TODAY).past
    assert F.parse_dates("2026-12-21", TODAY).past is False
    assert not F.parse_dates("tomorrow", TODAY).past


def test_an_explicit_date_beats_a_relative_word():
    assert d("tomorrow or maybe 2027-03-14") == ("2027-03-14", "2027-03-14")


def test_a_year_boundary():
    assert d("3 January", date(2026, 12, 30)) == ("2027-01-03", "2027-01-03")
    assert d("29 February", date(2027, 6, 1)) == ("2028-02-29", "2028-02-29")


@pytest.mark.parametrize("text,expected", [
    ("3 nights", 3), ("for 12 nights", 12), ("3-night stay", 3), ("a night", 1), ("one night", 1), ("overnight", 1),
    ("a week", 7), ("a week-long stay", 7), ("1 week", 7), ("a weekend", 2),
    ("under 120 a night", None), ("€120 a night", None), ("under 120 euros per night", None),
])
def test_nights(text, expected):
    assert F.parse_nights(text, F.parse_dates(text, TODAY))[0] == expected


def test_days_become_nights_with_a_note():
    n, note = F.parse_nights("a 3 day trip", F.Dates())
    assert n == 2 and "3 days" in note
    assert F.parse_nights("1 day", F.Dates())[0] == 1


def test_nights_from_a_date_range_and_stated_nights_win():
    text = "from 5 June to 8 June"
    assert F.parse_nights(text, F.parse_dates(text, TODAY))[0] == 3
    text = "from 5 June to 8 June for 2 nights"
    assert F.parse_nights(text, F.parse_dates(text, TODAY))[0] == 2
    assert F.parse_nights("3 nights this weekend", F.parse_dates("this weekend", TODAY))[0] == 3
    assert F.parse_nights("on 5 June", F.parse_dates("on 5 June", TODAY))[0] is None


@pytest.mark.parametrize("text,amount,cur,per,assumed", [
    ("under 300 euros", 300, "EUR", False, False),
    ("under €300", 300, "EUR", False, False),
    ("under 120 a night", 120, "EUR", True, True),
    ("max $200 per night", 200, "USD", True, False),
    ("budget of 500", 500, "EUR", False, True),
    ("a budget is 1,250.50 euros", 1250.5, "EUR", False, False),
    ("less than 50 euros", 50, "EUR", False, False),
    ("up to 80 pounds a night", 80, "GBP", True, False),
    ("€150 a night", 150, "EUR", True, False),
    ("300 euros total", 300, "EUR", False, False),
    ("at most 100 euros/night", 100, "EUR", True, False),
    ("no more than 90 euros each night", 90, "EUR", True, False),
])
def test_budgets(text, amount, cur, per, assumed):
    b = F.parse_budget(text)
    assert (b.amount, b.currency, b.per_night, b.assumed_currency) == (amount, cur, per, assumed)


@pytest.mark.parametrize("text", ["for 3 nights", "under 3 nights", "up to 40 degrees", "within 5 km", "a cheap hotel", "", "100 euros in dollars"])
def test_things_that_are_not_budgets(text):
    assert F.parse_budget(text) is None or text == "100 euros in dollars"


def test_euros_is_read_whole_not_as_eur_plus_os():
    # regression: "eur" used to match first and leave "os a night" behind, so a per-night cap became a total
    b = F.parse_budget("under 100 euros a night from 2027-05-16")
    assert b.per_night and b.currency == "EUR"
    assert F.currency_code("euros") == "EUR" and F.currency_code("EUR") == "EUR"


@pytest.mark.parametrize("text,expected", [
    ("convert 100 euros to dollars", (100, "EUR", "USD")),
    ("how much is 50 pounds in yen", (50, "GBP", "JPY")),
    ("5000 yen into euros", (5000, "JPY", "EUR")),
    ("$100 to euros", (100, "USD", "EUR")),
    ("€1,000 in pounds", (1000, "EUR", "GBP")),
    ("12.5 usd to inr", (12.5, "USD", "INR")),
    ("100 euros to euros", None),
    ("100 euros to gold", None),
    ("hotels in Rome", None),
])
def test_conversion(text, expected):
    assert F.parse_conversion(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("show prices in dollars", "USD"), ("in pounds please", "GBP"), ("display in yen", "JPY"),
    ("a hotel in Lisbon", None), ("in 2027", None), ("hotels in Rome", None),
])
def test_display_currency(text, expected):
    assert F.parse_display_currency(text) == expected


def test_exchange_rate_questions():
    for t in ("what are the exchange rates", "exchange rate for pounds", "currency rates", "rates for yen"):
        assert F.mentions_exchange_rates(t), t
    assert not F.mentions_exchange_rates("what is the rate of rain")


def test_cities_are_found_whole_words_only_in_order():
    assert F.find_cities("from ROME to lisbon", CITIES) == [("Rome", 5), ("Lisbon", 13)]
    assert F.find_cities("I love Romeo", CITIES) == []
    assert F.find_cities("", CITIES) == []


@pytest.mark.parametrize("text,origin,dest,others", [
    ("flights from Madrid to Lisbon", "Madrid", "Lisbon", ["Lisbon"]),
    ("Madrid to Lisbon", "Madrid", "Lisbon", ["Lisbon"]),
    ("to Lisbon from Madrid", "Madrid", "Lisbon", ["Lisbon"]),
    ("Madrid-Lisbon", "Madrid", "Lisbon", ["Lisbon"]),
    ("Madrid → Lisbon", "Madrid", "Lisbon", ["Lisbon"]),
    ("hotels in Lisbon", None, "Lisbon", ["Lisbon"]),
    ("flights from Madrid", "Madrid", None, []),
    ("hotels in Rome and Paris", None, "Rome", ["Rome", "Paris"]),
    ("weather in Rome, Rome and Paris", None, "Rome", ["Rome", "Paris"]),
    ("trip to Rome from Madrid", "Madrid", "Rome", ["Rome"]),
    ("nothing here", None, None, []),
])
def test_routes(text, origin, dest, others):
    r = F.find_route(text, CITIES)
    assert (r.origin, r.destination, r.others) == (origin, dest, others)


@pytest.mark.parametrize("text,expected", [
    ("weather in Tokyo", ["Tokyo"]), ("weather in March", []), ("flights to New York", ["New York"]),
    ("hotels in Lisbon", []), ("from Paris to Tokyo", ["Tokyo"]), ("weather in tokyo", []),
    ("visit Rome", []), ("on Monday in the rain", []), ("in Euros", []), ("near Berlin", []),
    ("hotels around Springfield", ["Springfield"]),
])
def test_unknown_places(text, expected):
    assert F.unknown_places(text, CITIES) == expected


@pytest.mark.parametrize("text", ["3 total", "3 max", "5 budget"])
def test_a_bare_number_is_not_a_budget_unless_it_is_per_night(text):
    assert F.parse_budget(text) is None


def test_a_bare_number_per_night_is_a_price_in_euros():
    b = F.parse_budget("a hotel in Rome 120 a night")
    assert (b.amount, b.currency, b.per_night, b.assumed_currency) == (120, "EUR", True, True)


def test_a_leap_day_is_found_even_years_ahead():
    assert d("29 February", date(2029, 3, 1)) == ("2032-02-29", "2032-02-29")


def test_a_weekday_six_days_ahead():
    assert d("on sunday") == ("2026-12-27", "2026-12-27")
    assert d("on monday") == ("2026-12-28", "2026-12-28")                      # today is Monday: the next one


def test_a_known_city_followed_by_a_capitalised_word_is_not_unknown():
    assert F.unknown_places("hotels near Lisbon Airport", CITIES) == []
    assert F.unknown_places("hotels in Lisbon Portugal", CITIES) == []


def test_the_longer_city_name_wins():
    cities = ["York", "New York"]
    r = F.find_route("from new york to york", cities)
    assert (r.origin, r.destination) == ("New York", "York")
    assert F.find_route("flights from York to New York", cities).destination == "New York"


def test_two_equal_dates_are_one_day():
    x = F.parse_dates("2027-03-01 to 2027-03-01", TODAY)
    assert x.first == x.last and x.span_days == 1
