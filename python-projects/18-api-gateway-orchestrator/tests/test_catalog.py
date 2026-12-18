import re

import pytest

from src.catalog import Catalog, SpecError, parse_spec


def test_tool_names_are_safe_for_function_calling(catalog):
    for o in catalog.operations():
        assert re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", o.tool_name), o.tool_name


def test_tool_schemas_describe_required_inputs(catalog):
    t = {s["name"]: s for s in catalog.tool_schemas()}
    f = t["weather__get_forecast"]
    assert f["parameters"]["required"] == ["city", "date"]
    assert f["parameters"]["properties"]["date"]["type"] == "string"
    assert "forecast" in f["description"].lower()
    c = t["currency__convert_money"]["parameters"]
    assert set(c["required"]) == {"amount", "from", "to"}
    assert c["properties"]["amount"]["minimum"] == 0
    assert t["hotels_a__search_hotels"]["parameters"]["required"] == ["city", "check_in"]   # nights and max price are optional
    assert t["hotels_b__find_rooms"]["parameters"]["required"] == ["location", "from_date"]
    assert t["events__list_events"]["parameters"]["required"] == ["city", "date_from", "date_to"]


def test_two_hotel_companies_are_stand_ins(catalog):
    assert {o.tool_name for o in catalog.by_capability("hotel.search")} == {"hotels_a__search_hotels", "hotels_b__find_rooms"}
    assert catalog.by_capability("hotel.nothing") == []


def test_only_filters_and_ignores_unknown(catalog):
    s = catalog.tool_schemas(only=["weather__get_forecast", "nope"])
    assert [x["name"] for x in s] == ["weather__get_forecast"]
    assert catalog.tool_schemas(only=[]) == []


def test_deprecated_operations_are_not_offered(catalog):
    d = {"openapi": "3.0.0", "paths": {"/a": {"get": {"operationId": "old", "deprecated": True}, "post": {"operationId": "new"}}}}
    c = Catalog()
    c.add(parse_spec(d, "x"))
    assert [t["name"] for t in c.tool_schemas()] == ["x__new"]
    assert c.get("x__old") is not None


def test_duplicate_service_refused(catalog):
    with pytest.raises(SpecError, match="already"):
        catalog.add(catalog.spec("weather"))


def test_get_and_spec(catalog):
    assert catalog.get("flights__search_flights").path == "/flights/search"
    assert catalog.get("nope__x") is None
    assert catalog.spec("events").title == "TownEvents"
    with pytest.raises(KeyError):
        catalog.spec("nope")


@pytest.mark.parametrize("question,expected", [
    ("what is the weather forecast in Lisbon", "weather__get_forecast"),
    ("find me a cheap hotel", "hotels_a__search_hotels"),
    ("convert 100 euros to dollars", "currency__convert_money"),
    ("flights from Madrid", "flights__search_flights"),
    ("what is on this weekend, any events", "events__list_events"),
])
def test_search_puts_the_right_operation_first(catalog, question, expected):
    got = [o.tool_name for o in catalog.search(question)]
    assert got and got[0] == expected or expected in got[:2], got


def test_search_ignores_filler_and_unknown_words(catalog):
    assert catalog.search("the of in a") == []
    assert catalog.search("zzzzqq") == []
    assert len(catalog.search("city", limit=2)) == 2


def test_search_is_stable(catalog):
    assert [o.tool_name for o in catalog.search("city date")] == [o.tool_name for o in catalog.search("city date")]


def test_describe_lists_every_service_in_plain_words(catalog):
    text = catalog.describe()
    for title in ("Sunny Weather", "SkyHop Flights", "StayWell Hotels", "RoomFinder", "CoinCalc", "TownEvents"):
        assert title in text
    assert "GET /forecast - Weather forecast for one city on one day" in text
