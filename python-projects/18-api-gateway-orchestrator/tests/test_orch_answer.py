import asyncio

import pytest

from src.orchestrator import Orchestrator, build_answer
from src.orchestrator.answer import day, euros, who
from src.planner import Plan, Ref, Step

from orchkit import FLIGHTS, HOTELS, FakeGateway, good, result

HOTEL = {"city": "Rome", "start_date": "2027-05-14", "nights": 2}
FLY = {"origin": "Madrid", "destination": "Rome", "date": "2027-05-14"}
TOTAL = Ref("s1", ("normalized", 0, "total_price"))


def answer(catalog, steps, handler=None, constraints=None, notes=None, q="q"):
    p = Plan(q, steps, constraints or {}, notes or [])
    run = asyncio.run(Orchestrator(FakeGateway(catalog, handler)).run(p))
    return build_answer(p, run), run


def failing(*names, kind="server_error"):
    return lambda n, a: result(ok=False, kind=kind, message=f"{n} broke", service="x") if n in names else good(n, a)


def test_each_kind_of_result_has_a_plain_line(catalog):
    steps = [Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"}), Step("s2", "flight.search", FLY),
             Step("s3", "hotel.search", HOTEL), Step("s4", "events.list", {"city": "Rome", "date_from": "2027-05-14", "date_to": "2027-05-16"}),
             Step("s5", "currency.convert", {"amount": 250, "from": "EUR", "to": "USD"}), Step("s6", "currency.rates", {})]
    a, _ = answer(catalog, steps)
    assert a.complete and a.problems == [] and a.headline == "Here is what I found (6 lookups, all worked)."
    assert a.lines[0] == "Rome on Fri 14 May: sunny, 12 to 21 °C, 30% chance of rain"
    assert a.lines[1] == "Flights Madrid to Rome on Fri 14 May: 2 found, cheapest BlueJet at 18:00 for 90.5 euros"
    assert a.lines[2] == ("Hotels in Rome from Fri 14 May for 2 nights: 2 found, cheapest Cheap Inn (2 stars) at 100 euros "
                          "in total (50 a night)")
    assert a.lines[3].startswith("Events in Rome (Fri 14 May to Sun 16 May): 6 found: Show 0 on Fri 14 May (25 euros); Show 1 on Fri 14 May (free);")
    assert a.lines[3].endswith(", and 2 more") and a.lines[3].count(" on Fri 14 May") == 4
    assert a.lines[4] == "250 EUR is 270 USD"
    assert a.lines[5] == "Rates against the euro: USD 1.08, JPY 163.5"


def test_the_cheapest_is_picked_by_total_even_if_the_list_is_in_another_order(catalog):
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL)], lambda n, a: result(normalized=list(reversed(HOTELS))))
    assert "cheapest Cheap Inn" in a.lines[0]
    a, _ = answer(catalog, [Step("s1", "flight.search", FLY)], lambda n, a: result(normalized=list(reversed(FLIGHTS))))
    assert "BlueJet" in a.lines[0]


def test_empty_results_are_said_not_hidden(catalog):
    empty = lambda n, a: result(normalized=[])
    a, _ = answer(catalog, [Step("s1", "hotel.search", {**HOTEL, "max_price_per_night": 20})], empty)
    assert a.lines[0].endswith("none match (try a higher price limit)")
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL)], empty)
    assert a.lines[0].endswith("none match") and "higher" not in a.lines[0]
    a, _ = answer(catalog, [Step("s1", "flight.search", FLY)], empty)
    assert a.lines[0].endswith("none found")
    a, _ = answer(catalog, [Step("s1", "events.list", {"city": "Rome", "date_from": "2027-05-14", "date_to": "2027-05-14"})], empty)
    assert a.lines[0].endswith("nothing on")


def test_one_night_is_not_plural_and_few_events_show_no_more_line(catalog):
    a, _ = answer(catalog, [Step("s1", "hotel.search", {**HOTEL, "nights": 1})])
    assert "for 1 night:" in a.lines[0]
    a, _ = answer(catalog, [Step("s1", "events.list", {"city": "Rome", "date_from": "2027-05-14", "date_to": "2027-05-14"})],
                  lambda n, a: result(normalized=[{"name": "A", "date": "2027-05-14", "price_eur": 5.5}]))
    assert a.lines[0].endswith("1 found: A on Fri 14 May (5.5 euros)")


def test_a_converted_hotel_total_reads_as_such(catalog):
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"})])
    assert a.lines[1] == "The cheapest hotel total, 100 EUR, is about 108 USD"


def test_a_fallback_is_mentioned(catalog):
    h = lambda n, a: result(normalized=HOTELS, service="hotels_b", via_fallback=True, tried=["hotels_a__search_hotels", "hotels_b__find_rooms"])
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL)], h)
    assert a.lines[0].endswith("(RoomFinder answered because StayWell was not responding)")


def test_what_failed_is_listed_with_the_reason_and_the_rest_still_answers(catalog):
    steps = [Step("s1", "hotel.search", HOTEL, why="hotels in Rome"),
             Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"}, why="the hotel total in USD"),
             Step("s3", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})]
    a, run = answer(catalog, steps, failing("hotel.search"))
    assert not a.complete and a.headline == "Here is what I found (1 of 3 lookups worked)." and len(a.lines) == 1
    assert a.problems == ["hotels in Rome: hotel.search broke", "the hotel total in USD: waiting on s1, which did not give an answer"]
    assert "- NOT FOUND: hotels in Rome: hotel.search broke" in a.text


def test_nothing_working_is_said_plainly(catalog):
    a, _ = answer(catalog, [Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})], failing("weather.forecast"))
    assert a.headline == "I could not find anything: none of the lookups worked." and a.lines == [] and len(a.problems) == 1


def test_a_step_without_a_reason_text_is_named_by_its_job(catalog):
    a, _ = answer(catalog, [Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})],
                  lambda n, a: result(ok=False, kind="timeout", message=""))
    assert a.problems == ["weather.forecast: timeout"]


# ---- the budget check --------------------------------------------------------------------------------

def budget(catalog, steps, limit, handler=None):
    a, _ = answer(catalog, steps, handler, constraints={"budget_total_eur": limit})
    return a.checks[0]


def test_within_budget(catalog):
    c = budget(catalog, [Step("s1", "hotel.search", HOTEL)], 300)
    assert (c.name, c.ok) == ("budget", True)
    assert c.message == "Budget of 300 euros: within budget. The cheapest hotel in Rome costs 100 euros, 200 to spare. Events are not counted."


def test_over_budget(catalog):
    c = budget(catalog, [Step("s1", "hotel.search", HOTEL)], 80)
    assert c.ok is False and "over budget" in c.message and "costs 100 euros, 20 too much." in c.message


def test_exactly_on_budget_is_within(catalog):
    c = budget(catalog, [Step("s1", "hotel.search", HOTEL)], 100)
    assert c.ok is True and "0 to spare" in c.message


def test_hotel_and_flight_are_added_up(catalog):
    c = budget(catalog, [Step("s1", "flight.search", FLY), Step("s2", "hotel.search", HOTEL)], 200)
    assert c.ok is True and "100 (cheapest hotel in Rome) + 90.5 (cheapest flight to Rome) = 190.5 euros, 9.5 to spare" in c.message
    c = budget(catalog, [Step("s1", "flight.search", FLY), Step("s2", "hotel.search", HOTEL)], 190)
    assert c.ok is False and "0.5 too much" in c.message


def test_each_city_gets_its_own_hotel_in_the_sum(catalog):
    steps = [Step("s1", "hotel.search", HOTEL), Step("s2", "hotel.search", {**HOTEL, "city": "Paris"})]
    c = budget(catalog, steps, 150)
    assert c.ok is False and "200 euros" in c.message


def test_the_budget_is_not_judged_without_a_price(catalog):
    c = budget(catalog, [Step("s1", "hotel.search", HOTEL)], 300, failing("hotel.search"))
    assert c.ok is None and "could not be checked" in c.message and "hotel in Rome" in c.message
    c = budget(catalog, [Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})], 300)
    assert c.ok is None and "a hotel" in c.message
    c = budget(catalog, [Step("s1", "hotel.search", HOTEL), Step("s2", "flight.search", FLY)], 300, failing("flight.search"))
    assert c.ok is None and "a flight" in c.message
    c = budget(catalog, [Step("s1", "hotel.search", HOTEL)], 300, lambda n, a: result(normalized=[]))
    assert c.ok is None


def test_no_budget_no_check(catalog):
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL)])
    assert a.checks == []


def test_prices_not_shown_in_the_asked_currency_are_flagged(catalog):
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL)], constraints={"display_currency": "USD"})
    assert a.checks[0].name == "display_currency" and a.checks[0].ok is None and "USD" in a.checks[0].message
    steps = [Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": TOTAL, "from": "EUR", "to": "USD"})]
    a, _ = answer(catalog, steps, constraints={"display_currency": "USD"})
    assert a.checks == []
    a, _ = answer(catalog, steps, failing("currency.convert"), constraints={"display_currency": "USD"})
    assert a.checks == [] and len(a.problems) == 1                       # said once, as a problem, not twice
    a, _ = answer(catalog, [Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})], constraints={"display_currency": "USD"})
    assert a.checks == []


# ---- the whole text ------------------------------------------------------------------------------------

def test_text_has_everything_in_order(catalog):
    a, _ = answer(catalog, [Step("s1", "hotel.search", HOTEL), Step("s2", "weather.forecast", {"city": "Rome", "date": "2027-05-14"})],
                  failing("weather.forecast"), constraints={"budget_total_eur": 300}, notes=["No date was given."], q="my question")
    lines = a.text.split("\n")
    assert lines[0].startswith("Here is what I found (1 of 2") and lines[1].startswith("- Hotels in Rome")
    assert lines[2].startswith("- NOT FOUND: ") and lines[3].startswith("* Budget of 300") and lines[4] == "(Note: No date was given.)"
    d = a.to_dict()
    assert d["question"] == "my question" and d["text"] == a.text and d["complete"] is False and d["checks"][0]["ok"] is True


def test_a_refused_plan_gives_an_answer_that_says_nothing_was_run(catalog):
    a, run = answer(catalog, [Step("s1", "pool.clean", {})])
    assert run.refused and "did not run" in a.headline and "pool.clean" in a.problems[0] and a.lines == [] and not a.complete


def test_small_helpers():
    assert euros(100) == "100" and euros(100.0) == "100" and euros(90.5) == "90.5" and euros(12.34) == "12.34" and euros(1234.5) == "1,234.5"
    assert euros(0) == "0" and euros(0.1 + 0.2) == "0.3"
    assert day("2027-05-14") == "Fri 14 May" and day("garbage") == "garbage" and day(None) == "None"
    assert who("hotels_a") == "StayWell" and who("hotels_b") == "RoomFinder" and who("weather") == "weather" and who(None) == "a service"


def test_exactly_four_events_need_no_more_line_and_a_single_lookup_is_singular(catalog):
    four = lambda n, a: result(normalized=[{"name": f"E{i}", "date": "2027-05-14", "price_eur": 0.0} for i in range(4)])
    a, _ = answer(catalog, [Step("s1", "events.list", {"city": "Rome", "date_from": "2027-05-14", "date_to": "2027-05-14"})], four)
    assert "4 found" in a.lines[0] and "more" not in a.lines[0]
    assert a.headline == "Here is what I found (1 lookup, all worked)."


def test_a_service_name_without_a_nickname_reads_as_words():
    assert who("hotels_c") == "hotels c" and who("") == "a service"


def test_money_and_time_words():
    from src.orchestrator.answer import ago, money
    assert money(0) == "0.0 cents" and money(0.0204) == "2.0 cents" and money(0.999) == "99.9 cents" and money(1) == "1.00 euros" and money(12.345) == "12.35 euros"
    assert ago(0) == "0 seconds ago" and ago(1) == "1 second ago" and ago(89) == "89 seconds ago" and ago(90) == "2 minutes ago"
    assert ago(5399) == "90 minutes ago" and ago(5400) == "2 hours ago" and ago(7200) == "2 hours ago"


def cached_answer(catalog, caches, costs=(0.0, 0.0), saved=0.0, ages=0.0):
    """An answer for a plan of weather steps whose results claim to come from the cache in the given ways."""
    steps = [Step(f"s{i + 1}", "weather.forecast", {"city": "Rome", "date": f"2027-05-1{i}"}) for i in range(len(caches))]
    out = iter(zip(caches, costs))

    def handler(n, a):
        c, cost = next(out)
        r = good(n, a)
        r.cache, r.cost_eur, r.saved_eur, r.age_s = c, cost, (0.01 if c in ("hit", "shared") else 0.0), ages
        return r
    p = Plan("q", steps)
    run = asyncio.run(Orchestrator(FakeGateway(catalog, handler), max_parallel=1).run(p))
    return build_answer(p, run)


def test_the_cost_line_in_each_situation(catalog):
    assert cached_answer(catalog, [None, None]).cost == ""
    a = cached_answer(catalog, ["miss", "miss"], costs=(0.01, 0.002))
    assert a.cost == "1.2 cents for 2 paid lookups." and a.text.splitlines()[-1] == "Cost: 1.2 cents for 2 paid lookups."
    assert cached_answer(catalog, ["miss"], costs=(0.01,)).cost == "1.0 cents for 1 paid lookup."
    assert cached_answer(catalog, ["hit"]).cost == "nothing was paid for; 1 answer came from the cache or a shared call and saved 1.0 cents."
    a = cached_answer(catalog, ["hit", "shared", "miss"], costs=(0, 0, 0.01))
    assert a.cost == "1.0 cents for 1 paid lookup; 2 answers came from the cache or a shared call and saved 2.0 cents."
    assert cached_answer(catalog, ["stale"]).cost == "nothing was paid for; 1 answer was an older one, used because the service did not respond."
    assert "2 answers were older ones" in cached_answer(catalog, ["stale", "stale"]).cost


def test_an_older_answer_is_marked_on_its_line(catalog):
    a = cached_answer(catalog, ["stale"], ages=300)
    assert a.lines[0].endswith("[an earlier answer from 5 minutes ago, because the service did not respond]")
    assert "an earlier answer" not in cached_answer(catalog, ["hit"], ages=300).lines[0]
