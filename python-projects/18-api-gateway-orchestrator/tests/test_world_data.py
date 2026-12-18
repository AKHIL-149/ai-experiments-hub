from datetime import date

import pytest

from src.world import data

D = date(2026, 5, 16)


def test_same_question_same_answer():
    assert data.weather_for("Lisbon", D) == data.weather_for("lisbon", D)
    assert data.flights_for("Madrid", "Lisbon", D) == data.flights_for("Madrid", "Lisbon", D)
    assert data.hotels_for("Rome", D, 2, supplier="a") == data.hotels_for("Rome", D, 2, supplier="a")


def test_unknown_city_is_refused_everywhere():
    for call in (lambda: data.weather_for("Atlantis", D), lambda: data.flights_for("Atlantis", "Rome", D),
                 lambda: data.hotels_for("Atlantis", D, 1, supplier="a"),
                 lambda: data.events_for("Atlantis", D, D)):
        with pytest.raises(data.UnknownCity):
            call()


def test_city_names_ignore_case_and_spaces():
    assert data.city_key("  LISBON ") == "lisbon"
    with pytest.raises(data.UnknownCity):
        data.city_key("")


def test_summer_is_warmer_than_winter_in_every_city():
    for key in data.CITIES:
        july = data.weather_for(key, date(2026, 7, 15))["high_c"]
        jan = data.weather_for(key, date(2026, 1, 15))["high_c"]
        assert july > jan + 5, key


def test_weather_is_sane():
    for key in data.CITIES:
        for day in (date(2026, 1, 3), date(2026, 5, 16), date(2026, 8, 30), date(2026, 12, 25)):
            w = data.weather_for(key, day)
            assert w["low_c"] < w["high_c"]
            assert 5 <= w["rain_chance_pct"] <= 95
            assert w["summary"] in ("rainy", "hot and sunny", "sunny", "mixed, some cloud")


def test_flights_four_cheapest_first_in_euros():
    f = data.flights_for("Madrid", "Lisbon", D)
    assert len(f) == 4
    assert [x["price_eur"] for x in f] == sorted(x["price_eur"] for x in f)
    assert all(x["origin"] == "Madrid" and x["destination"] == "Lisbon" for x in f)
    assert all(x["duration_min"] > 30 and x["price_eur"] > 0 for x in f)


def test_longer_routes_cost_more_on_average():
    near = data.flights_for("Lisbon", "Porto", D)
    far = data.flights_for("Lisbon", "Berlin", D)
    assert sum(x["price_eur"] for x in far) > sum(x["price_eur"] for x in near)


def test_flight_to_the_same_city_is_refused():
    with pytest.raises(ValueError):
        data.flights_for("Rome", "rome", D)


def test_hotels_five_sorted_and_total_matches_nights():
    for supplier in ("a", "b"):
        rows = data.hotels_for("Paris", D, 3, supplier=supplier)
        assert len(rows) == 5
        prices = [r["price_per_night_eur"] for r in rows]
        assert prices == sorted(prices)
        for r in rows:
            assert r["total_eur"] == pytest.approx(r["price_per_night_eur"] * 3, abs=0.02)
            assert 2 <= r["stars"] <= 5 and 6.5 <= r["rating"] <= 9.5


def test_the_two_hotel_companies_have_different_lists():
    a = {r["name"] for r in data.hotels_for("Rome", D, 1, supplier="a")}
    b = {r["name"] for r in data.hotels_for("Rome", D, 1, supplier="b")}
    assert a != b


def test_expensive_cities_cost_more():
    def avg(c):
        rows = data.hotels_for(c, D, 1, supplier="a")
        return sum(r["price_per_night_eur"] for r in rows) / 5
    assert avg("london") > avg("porto")


def test_events_stay_inside_the_window_and_cap_at_sixty_days():
    ev = data.events_for("Lisbon", date(2026, 5, 16), date(2026, 5, 18))
    assert all("2026-05-16" <= e["date"] <= "2026-05-18" for e in ev)
    long = data.events_for("Lisbon", date(2026, 1, 1), date(2027, 12, 31))
    assert max(e["date"] for e in long) <= "2026-03-01"


def test_events_empty_when_end_before_start():
    assert data.events_for("Lisbon", date(2026, 5, 18), date(2026, 5, 16)) == []


def test_convert():
    assert data.convert(100, "EUR", "USD") == 108.0
    assert data.convert(108, "usd", "eur") == 100.0
    assert data.convert(0, "EUR", "JPY") == 0.0
    with pytest.raises(KeyError):
        data.convert(1, "EUR", "XXX")


def test_haversine_is_symmetric_and_sensible():
    assert data.haversine_km("lisbon", "madrid") == pytest.approx(data.haversine_km("madrid", "lisbon"))
    assert 450 < data.haversine_km("lisbon", "madrid") < 550


def test_pinned_answers_so_the_pretend_world_never_changes_by_accident():
    """These values are what the world answered when this test was written. A demo, a recorded
    video and the evaluation questions all depend on it answering the same way for ever."""
    assert data.weather_for("Lisbon", D)["high_c"] == 23
    assert data.flights_for("Madrid", "Lisbon", D)[0]["price_eur"] == 70.26
    assert data.hotels_for("Lisbon", D, 1, supplier="a")[0]["price_per_night_eur"] == 66.24
    assert data.hotels_for("Lisbon", D, 1, supplier="b")[0]["price_per_night_eur"] == 80.9
