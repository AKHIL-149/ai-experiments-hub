import asyncio
import json
from datetime import date

import httpx
import pytest
from graphql import GraphQLError, parse

from src.catalog import Catalog, fetch_spec
from src.gateway import Gateway
from src.graphql_layer import (GraphQLLayer, MAX_DEPTH, MAX_FIELDS, MAX_QUERY_CHARS, MAX_ROOT_FIELDS, camel, check_limits,
                               create_app, pascal)
from src.planner import RulePlanner
from src.world.data import CITIES

from orchkit import EVENTS, FLIGHTS, HOTELS, WEATHER, FakeGateway, good, result

TODAY = date(2026, 12, 21)
NAMES = [v[0] for v in CITIES.values()]
HOTEL_Q = '{ hotelSearch(city: "Rome", startDate: "2027-05-14", nights: 2) { name totalPrice pricePerNight } }'


class Fake(FakeGateway):
    def connected(self):
        return ["weather", "hotels_a"]


def layer(catalog, handler=None, planner=True):
    gw = Fake(catalog, handler)
    return GraphQLLayer(gw, planner=RulePlanner(NAMES, today=TODAY) if planner else None, today=TODAY), gw


def run(layer_, q, variables=None, op=None):
    return asyncio.run(layer_.execute(q, variables, op))


# ---- names ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,expect", [("start_date", "startDate"), ("hotel.search", "hotelSearch"), ("id", "id"),
                                         ("max_price_per_night", "maxPricePerNight"), ("a.b_c", "aBC"),
                                         ("9lives", "f9lives"), ("", "field"), ("---", "field"), ("Hello World", "helloWorld"), ("startDate", "startDate"), ("EUR", "eur"), ("EUR_rate", "eurRate"), ("Id", "id")])
def test_camel(text, expect):
    assert camel(text) == expect


def test_pascal():
    assert pascal("hotel.search") == "HotelSearch" and pascal("x") == "X"


# ---- schema ----------------------------------------------------------------------------------------------

def test_one_root_field_per_job_not_per_service(catalog):
    L, _ = layer(catalog)
    roots = set(L.schema.query_type.fields)
    assert {"weatherCities", "weatherForecast", "flightSearch", "hotelSearch", "currencyRates", "currencyConvert",
            "eventsList", "services", "usage", "ask"} == roots          # two hotel companies, one field


def test_ask_is_absent_without_a_planner(catalog):
    L, _ = layer(catalog, planner=False)
    assert "ask" not in L.schema.query_type.fields


def test_no_mutations_and_arguments_by_meaning(catalog):
    L, _ = layer(catalog)
    assert L.schema.mutation_type is None
    args = L.schema.query_type.fields["hotelSearch"].args
    assert set(args) == {"city", "startDate", "nights", "maxPricePerNight"}
    assert str(args["city"].type) == "String!" and str(args["nights"].type) == "Int"
    assert str(L.schema.query_type.fields["currencyConvert"].args["amount"].type) == "Float!"


def test_result_fields_use_shared_names(catalog):
    L, _ = layer(catalog)
    fields = L.schema.type_map["HotelSearchResult"].fields
    assert {"id", "name", "pricePerNight", "totalPrice", "startDate"} <= set(fields)
    assert str(L.schema.query_type.fields["hotelSearch"].type) == "[HotelSearchResult!]"


def test_sdl_is_text_of_the_schema(catalog):
    L, _ = layer(catalog)
    assert "type Query" in L.sdl and "hotelSearch(" in L.sdl and "Mutation" not in L.sdl


# ---- running ---------------------------------------------------------------------------------------------

def test_a_query_calls_the_job_with_concept_names(catalog):
    L, gw = layer(catalog)
    r = run(L, HOTEL_Q)
    assert gw.calls == [("hotel.search", {"city": "Rome", "start_date": "2027-05-14", "nights": 2})]
    assert r["data"]["hotelSearch"][0] == {"name": "Cheap Inn", "totalPrice": 100.0, "pricePerNight": 50.0} \
        or r["data"]["hotelSearch"][0]["name"] == "Cheap Inn"
    assert "errors" not in r


def test_only_the_asked_fields_come_back(catalog):
    L, _ = layer(catalog)
    r = run(L, '{ hotelSearch(city: "Rome", startDate: "2027-05-14") { name } }')
    assert all(set(h) == {"name"} for h in r["data"]["hotelSearch"])


def test_unset_arguments_are_not_sent(catalog):
    L, gw = layer(catalog)
    run(L, '{ hotelSearch(city: "Rome", startDate: "2027-05-14") { name } }')
    assert gw.calls[0][1] == {"city": "Rome", "start_date": "2027-05-14"}


def test_aliases_and_variables(catalog):
    L, gw = layer(catalog)
    r = run(L, "query Q($c: String!) { a: hotelSearch(city: $c, startDate: \"2027-05-14\") { name } b: weatherForecast(city: $c, date: \"2027-05-14\") { summary } }",
            {"c": "Rome"})
    assert set(r["data"]) == {"a", "b"} and r["data"]["b"]["summary"] == "sunny"
    assert {c[0] for c in gw.calls} == {"hotel.search", "weather.forecast"}


def test_root_fields_run_at_the_same_time(catalog):
    gw = Fake(catalog, delay=0.1)
    L = GraphQLLayer(gw)
    q = '{ a: hotelSearch(city: "Rome", startDate: "2027-05-14") { name } b: weatherForecast(city: "Rome", date: "2027-05-14") { summary } c: eventsList(city: "Rome", dateFrom: "2027-05-14", dateTo: "2027-05-15") { name } }'
    r = run(L, q)
    assert gw.peak == 3 and r["extensions"]["gateway"]["elapsed_ms"] < 250


def test_a_missing_required_argument_is_refused_before_any_call(catalog):
    L, gw = layer(catalog)
    r = run(L, '{ hotelSearch(city: "Rome") { name } }')
    assert r["data"] is None and "startDate" in r["errors"][0]["message"] and gw.calls == []


def test_wrong_argument_type_is_refused(catalog):
    L, gw = layer(catalog)
    r = run(L, '{ hotelSearch(city: "Rome", startDate: "2027-05-14", nights: "two") { name } }')
    assert r["errors"] and gw.calls == []


def test_unknown_field_is_refused(catalog):
    L, gw = layer(catalog)
    r = run(L, '{ hotelSearch(city: "Rome", startDate: "x") { secret } }')
    assert "secret" in r["errors"][0]["message"] and gw.calls == []


def test_extensions_report_every_call(catalog):
    L, _ = layer(catalog)
    ext = run(L, HOTEL_Q)["extensions"]["gateway"]
    c = ext["calls"][0]
    assert c["capability"] == "hotel.search" and c["service"] == "hotels_a" and c["ok"] is True and c["via_fallback"] is False
    assert {"cache", "retries", "cost_eur", "saved_eur", "elapsed_ms"} <= set(c)
    assert ext["cost_eur"] == 0 and ext["saved_eur"] == 0


def test_costs_in_extensions_add_up(catalog):
    def h(name, args):
        r = good(name, args)
        r.cost_eur, r.saved_eur = (0.01, 0.0) if name == "hotel.search" else (0.0, 0.002)
        return r
    L, _ = layer(catalog, h)
    ext = run(L, '{ h: hotelSearch(city: "Rome", startDate: "2027-05-14") { name } w: weatherForecast(city: "Rome", date: "2027-05-14") { summary } }')["extensions"]["gateway"]
    assert ext["cost_eur"] == 0.01 and ext["saved_eur"] == 0.002


def test_fallback_is_visible(catalog):
    L, _ = layer(catalog, lambda n, a: result(normalized=HOTELS, service="hotels_b", via_fallback=True))
    c = run(L, HOTEL_Q)["extensions"]["gateway"]["calls"][0]
    assert c["service"] == "hotels_b" and c["via_fallback"] is True


def test_service_failure_is_a_plain_error_with_kind_and_other_fields_still_answer(catalog):
    def h(name, args):
        return result(ok=False, kind="server_error", message="hotels are down", service="hotels_a") if name == "hotel.search" else good(name, args)
    L, _ = layer(catalog, h)
    r = run(L, '{ h: hotelSearch(city: "Rome", startDate: "2027-05-14") { name } w: weatherForecast(city: "Rome", date: "2027-05-14") { summary } }')
    assert r["data"]["w"]["summary"] == "sunny"
    err = r["errors"][0]
    assert err["message"] == "hotels are down" and err["extensions"]["kind"] == "server_error" and err["path"] == ["h"]
    assert err["extensions"]["service"] == "hotels_a" and err["extensions"]["capability"] == "hotel.search"
    assert r["extensions"]["gateway"]["calls"][0]["ok"] is False


def test_a_failure_without_message_still_says_something(catalog):
    L, _ = layer(catalog, lambda n, a: result(ok=False, kind="timeout", message=""))
    assert "hotel.search" in run(L, HOTEL_Q)["errors"][0]["message"]


def test_surprises_are_hidden(catalog):
    def boom(name, args):
        raise RuntimeError("secret internal path /etc/passwd")
    L, _ = layer(catalog, boom)
    r = run(L, HOTEL_Q)
    assert "passwd" not in json.dumps(r) and r["errors"][0]["message"] == "Something went wrong inside the gateway."


def test_null_root_field_does_not_hide_siblings(catalog):
    L, _ = layer(catalog)
    r = run(L, '{ weatherForecast(city: "Rome", date: "2027-05-14") { summary highC lowC rainChancePct city date } }')
    assert r["data"]["weatherForecast"]["highC"] == WEATHER["high_c"]


# ---- limits ----------------------------------------------------------------------------------------------

def test_empty_and_non_text_queries(catalog):
    L, _ = layer(catalog)
    for q in ("", "   ", None, 5, ["x"]):
        assert run(L, q)["errors"][0]["message"] == "Send a query as text."


def test_long_query_refused(catalog):
    L, gw = layer(catalog)
    r = run(L, "{ services { name } } #" + "x" * MAX_QUERY_CHARS)
    assert "longer than" in r["errors"][0]["message"]
    assert len("x" * MAX_QUERY_CHARS) == MAX_QUERY_CHARS and gw.calls == []


def test_query_exactly_at_the_limit_is_accepted(catalog):
    L, _ = layer(catalog)
    q = "{ services { name } }"
    q = q + " " * (MAX_QUERY_CHARS - len(q))
    assert len(q) == MAX_QUERY_CHARS and "errors" not in run(L, q)


def test_syntax_error_has_a_location(catalog):
    L, _ = layer(catalog)
    r = run(L, "{ services { name }")
    assert r["data"] is None and r["errors"][0]["locations"][0]["line"] == 1


def test_variables_must_be_an_object_of_sane_size(catalog):
    L, _ = layer(catalog)
    assert "Variables" in run(L, "{ services { name } }", ["x"])["errors"][0]["message"]
    assert "Variables" in run(L, "{ services { name } }", {"a": "x" * 30_000})["errors"][0]["message"]


def deep(n):
    return "{ services " + "{ x " * n + "}" * n + " }"


def nested(levels):
    return "{ " + "".join("a { " for _ in range(levels - 1)) + "b" + " }" * (levels - 1) + " }"


def test_depth_limit_edges():
    ok = parse(nested(MAX_DEPTH))
    check_limits(ok)
    with pytest.raises(GraphQLError, match="nested more than"):
        check_limits(parse(nested(MAX_DEPTH + 1)))


def test_depth_counted_through_fragments_and_inline_fragments():
    q = "query { ...F } fragment F on Query { " + "a { " * MAX_DEPTH + "b" + " }" * MAX_DEPTH + " }"
    with pytest.raises(GraphQLError, match="nested more than"):
        check_limits(parse(q))
    q2 = "{ ... on Query { " + "a { " * MAX_DEPTH + "b" + " }" * MAX_DEPTH + " } }"
    with pytest.raises(GraphQLError, match="nested more than"):
        check_limits(parse(q2))


def test_fragment_cycles_do_not_hang():
    check_limits(parse("query { ...A } fragment A on Query { ...B } fragment B on Query { ...A }"))


def test_unknown_fragment_is_left_to_validation(catalog):
    L, _ = layer(catalog)
    r = run(L, "{ ...Nope }")
    assert r["errors"]


def test_root_field_limit_edges():
    many = lambda n: "{ " + " ".join(f"f{i}: services {{ name }}" for i in range(n)) + " }"
    check_limits(parse(many(MAX_ROOT_FIELDS)))
    with pytest.raises(GraphQLError, match="at once"):
        check_limits(parse(many(MAX_ROOT_FIELDS + 1)))


def test_root_fields_counted_through_fragments():
    n = MAX_ROOT_FIELDS + 1
    body = " ".join(f"f{i}: services {{ name }}" for i in range(n))
    with pytest.raises(GraphQLError, match="at once"):
        check_limits(parse("{ ...F } fragment F on Query { " + body + " }"))
    with pytest.raises(GraphQLError, match="at once"):
        check_limits(parse("{ ... on Query { " + body + " } }"))


def test_total_field_limit():
    wide = lambda n: "{ a { " + " ".join("b" for _ in range(n)) + " } }"
    check_limits(parse(wide(MAX_FIELDS - 1)))                         # a + 119 = exactly the limit
    with pytest.raises(GraphQLError, match=f"more than {MAX_FIELDS} fields"):
        check_limits(parse(wide(MAX_FIELDS)))


def test_introspection_is_allowed_and_not_counted(catalog):
    L, _ = layer(catalog)
    r = run(L, "{ __schema { queryType { name } } __type(name: \"Query\") { name } }")
    assert r["data"]["__schema"]["queryType"]["name"] == "Query"


def test_operation_name_chooses_which_to_limit():
    q = "query Big " + nested(MAX_DEPTH + 2) + " query Small { services { name } }"
    check_limits(parse(q), "Small")
    with pytest.raises(GraphQLError, match="nested more than"):
        check_limits(parse(q), "Big")
    with pytest.raises(GraphQLError, match="nested more than"):
        check_limits(parse(q), None)
    check_limits(parse(q), "Nope")                                    # validation reports a missing operation


def test_mutation_and_subscription_refused(catalog):
    L, _ = layer(catalog)
    assert run(L, "mutation { x }")["errors"]
    assert run(L, "subscription { x }")["errors"]


# ---- other root fields ------------------------------------------------------------------------------------

def test_services_field(catalog):
    L, _ = layer(catalog)
    r = run(L, "{ services { name title operations connected } }")["data"]["services"]
    by = {s["name"]: s for s in r}
    assert set(by) == {"weather", "flights", "hotels_a", "hotels_b", "currency", "events"}
    assert by["weather"]["connected"] is True and by["flights"]["connected"] is False and by["weather"]["operations"] == 2


def test_usage_is_null_when_not_counted_and_a_snapshot_when_it_is(catalog):
    L, gw = layer(catalog)
    assert run(L, "{ usage }")["data"]["usage"] is None

    async def snap():
        return {"requests": 3}
    gw.snapshot = snap
    assert run(L, "{ usage }")["data"]["usage"] == {"requests": 3}


def test_ask_answers_through_the_planner_and_orchestrator(catalog):
    L, gw = layer(catalog)
    r = run(L, '{ ask(question: "weather in Rome tomorrow") { status complete text lines cost costEur savedEur steps { job service status } } }')
    ask = r["data"]["ask"]
    assert ask["status"] == "plan" and ask["complete"] is True and "Rome" in ask["text"] and ask["steps"][0]["job"] == "weather.forecast"
    assert ask["steps"][0]["service"] == "weather" and ask["steps"][0]["status"] == "ok"
    assert [c["capability"] for c in r["extensions"]["gateway"]["calls"]] == ["weather.forecast"]


def test_ask_refusal_is_an_answer_not_an_error(catalog):
    L, gw = layer(catalog)
    r = run(L, '{ ask(question: "book me a flight to Rome") { status message complete steps { job } } }')
    ask = r["data"]["ask"]
    assert "errors" not in r and ask["status"] == "refused" and ask["message"] and ask["complete"] is False and ask["steps"] == [] and gw.calls == []


def test_ask_fresh_is_passed_on(catalog):
    seen = []

    class Spy:
        async def run(self, plan, today=None, *, fresh=False):
            seen.append(fresh)
            raise RuntimeError("stop")
    L, _ = layer(catalog)
    L.orchestrator = Spy()
    run(L, '{ ask(question: "weather in Rome tomorrow", fresh: true) { text } }')
    run(L, '{ ask(question: "weather in Rome tomorrow") { text } }')
    assert seen == [True, False]


def test_ask_needs_a_question(catalog):
    L, _ = layer(catalog)
    assert run(L, "{ ask { status } }")["errors"]


def test_ask_works_with_an_async_planner(catalog):
    class AsyncPlanner:
        async def plan(self, question):
            return RulePlanner(NAMES, today=TODAY).plan_sync(question)
    gw = Fake(catalog)
    L = GraphQLLayer(gw, planner=AsyncPlanner(), today=TODAY)
    assert run(L, '{ ask(question: "weather in Rome tomorrow") { status } }')["data"]["ask"]["status"] == "plan"


# ---- web endpoint ------------------------------------------------------------------------------------------

def client(catalog):
    from fastapi.testclient import TestClient
    L, gw = layer(catalog)
    return TestClient(create_app(L)), gw


def test_endpoint_runs_a_query(catalog):
    c, _ = client(catalog)
    r = c.post("/graphql", json={"query": HOTEL_Q})
    assert r.status_code == 200 and r.json()["data"]["hotelSearch"]


def test_endpoint_variables_and_operation_name(catalog):
    c, _ = client(catalog)
    r = c.post("/graphql", json={"query": "query A($c:String!){ w: weatherForecast(city:$c, date:\"2027-05-14\"){summary} } query B { services { name } }",
                                 "variables": {"c": "Rome"}, "operationName": "A"})
    assert r.json()["data"]["w"]["summary"] == "sunny"


def test_endpoint_rejects_bad_bodies(catalog):
    c, gw = client(catalog)
    assert c.post("/graphql", content=b"not json").status_code == 400
    assert c.post("/graphql", json=[1]).status_code == 400
    assert c.post("/graphql", json={"nope": 1}).status_code == 400
    assert c.post("/graphql", content=b"{" + b" " * 200_000 + b"}").status_code == 413
    assert gw.calls == []


def test_endpoint_ignores_a_non_text_operation_name(catalog):
    c, _ = client(catalog)
    assert c.post("/graphql", json={"query": "{ services { name } }", "operationName": 5}).json()["data"]


def test_endpoint_has_no_get_for_queries_and_serves_the_schema(catalog):
    c, _ = client(catalog)
    assert c.get("/graphql").status_code == 405
    assert "type Query" in c.get("/graphql/schema").text
    assert c.get("/health").json() == {"status": "ok"}


# ---- with the real pretend services ----------------------------------------------------------------------

def test_with_real_services_two_hotel_companies_one_field(world, catalog):
    async def go():
        clients = {n: httpx.AsyncClient(transport=httpx.ASGITransport(app=a), base_url="http://x") for n, a in world.apps.items()}
        gw = Gateway(catalog)
        for n, c in clients.items():
            gw.add_service(n, c)
        L = GraphQLLayer(gw)
        q = '{ hotelSearch(city: "Lisbon", startDate: "2027-05-14", nights: 2) { name totalPrice } }'
        ok = await L.execute(q)
        world.chaos["hotels_a"].set("error", status=503)
        down = await L.execute(q)
        bad = await L.execute('{ hotelSearch(city: "Atlantis", startDate: "2027-05-14") { name } }')
        for c in clients.values():
            await c.aclose()
        return ok, down, bad
    ok, down, bad = asyncio.run(go())
    assert ok["extensions"]["gateway"]["calls"][0]["service"] == "hotels_a"
    assert down["extensions"]["gateway"]["calls"][0]["service"] == "hotels_b" and down["extensions"]["gateway"]["calls"][0]["via_fallback"]
    assert [h["name"] for h in ok["data"]["hotelSearch"]] and [h["name"] for h in down["data"]["hotelSearch"]]
    assert bad["errors"][0]["extensions"]["kind"] == "client_error"
