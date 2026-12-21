"""Edge cases found by planting deliberate bugs in the GraphQL layer and the mock generator."""
import asyncio
import re
import uuid
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from graphql import GraphQLError, parse

import src.graphql_layer.limits as L
from src.catalog import Catalog, parse_spec
from src.graphql_layer import GraphQLLayer, check_limits, create_app
from src.mockgen import Generator, build_mock_app, compare_shapes, free_form_paths
from src.mockgen import generate as G
from src.mockgen.contract import contract_report
from src.planner import RulePlanner
from src.world.chaos import Chaos
from src.world.data import CITIES

from orchkit import FakeGateway, good, result
from test_graphql_layer import HOTEL_Q, NAMES, TODAY, Fake, layer, run
from test_mockgen import SPEC, _json, _q


def test_limits_are_these_numbers():
    assert (L.MAX_DEPTH, L.MAX_ROOT_FIELDS, L.MAX_FIELDS, L.MAX_QUERY_CHARS) == (6, 8, 120, 4000)
    assert G.MAX_ITEMS == 10


# ---- GraphQL layer ----------------------------------------------------------------------------------------------

def gw_catalog(response_schema):
    doc = {"openapi": "3.0.0", "info": {"title": "T"}, "paths": {"/t": {"get": {"operationId": "t", "x-capability": "thing.get",
           "parameters": [_q("q", {"type": "string"})], "responses": {"200": _json(response_schema)}}}}}
    cat = Catalog()
    cat.add(parse_spec(doc, "thing"))
    return cat


def test_a_result_with_no_fixed_fields_is_json(catalog):
    cat = gw_catalog({"type": "object", "properties": {}})
    gw = FakeGateway(cat, lambda n, a: result(normalized={"free": [1, 2]}, service="thing"))
    r = run(GraphQLLayer(gw), "{ thingGet(q: \"x\") }")
    assert r["data"]["thingGet"] == {"free": [1, 2]}


def test_explicit_null_arguments_are_not_sent(catalog):
    L_, gw = layer(catalog)
    run(L_, '{ hotelSearch(city: "Rome", startDate: "2027-05-14", nights: null) { name } }')
    assert gw.calls[0][1] == {"city": "Rome", "start_date": "2027-05-14"}


def test_the_shared_names_come_back_not_the_raw_ones(catalog):
    def h(n, a):
        r = good(n, a)
        r.data = [{"raw": 1}]
        return r
    L_, _ = layer(catalog, h)
    assert run(L_, HOTEL_Q)["data"]["hotelSearch"][0]["name"] == "Cheap Inn"


def test_ask_gets_todays_date_and_reports_cost(catalog):
    seen = {}

    class Spy:
        async def run(self, plan, today=None, *, fresh=False):
            seen["today"] = today
            return await real.run(plan, today=today, fresh=fresh)
    from src.orchestrator import Orchestrator

    def h(n, a):
        r = good(n, a)
        r.cost_eur, r.saved_eur = 0.25, 0.5
        return r
    L_, gw = layer(catalog, h)
    real = L_.orchestrator = Orchestrator(gw)
    L_.orchestrator = Spy()
    r = run(L_, '{ ask(question: "weather in Rome tomorrow") { costEur savedEur } }')
    assert seen["today"] == TODAY
    assert r["data"]["ask"]["costEur"] == 0.25 and r["data"]["ask"]["savedEur"] == 0.5


def test_ask_steps_are_listed_in_extensions_with_costs(catalog):
    def h(n, a):
        r = good(n, a)
        r.cost_eur = 0.01
        return r
    L_, _ = layer(catalog, h)
    r = run(L_, '{ ask(question: "weather in Rome tomorrow") { text } }')
    calls = r["extensions"]["gateway"]["calls"]
    assert len(calls) == 1 and calls[0]["cost_eur"] == 0.01 and r["extensions"]["gateway"]["cost_eur"] == 0.01


def many_roots(n, extra=""):
    return "{ " + " ".join(f"r{i}: services {{ name }}" for i in range(n)) + extra + " }"


def test_operation_name_limits_apply_through_execute(catalog):
    L_, _ = layer(catalog)
    q = "query Big " + many_roots(9) + " query Small { services { name } }"
    assert "errors" not in run(L_, q, op="Small")
    assert "at once" in run(L_, q, op="Big")["errors"][0]["message"]


def test_limit_errors_come_back_as_plain_errors(catalog):
    L_, gw = layer(catalog)
    r = run(L_, many_roots(9))
    assert r["data"] is None and r["errors"] == [{"message": "The query asks for 9 things at once; the most allowed is 8."}] and gw.calls == []


def test_syntax_errors_list_locations(catalog):
    L_, _ = layer(catalog)
    e = run(L_, "{ services { name }")["errors"][0]
    assert e["locations"] and e["locations"][0]["column"] > 1


def test_field_errors_have_locations(catalog):
    L_, _ = layer(catalog, lambda n, a: result(ok=False, kind="timeout", message="slow"))
    e = run(L_, HOTEL_Q)["errors"][0]
    assert e["locations"][0]["line"] == 1 and e["locations"][0]["column"] >= 3


def test_variables_reach_the_query(catalog):
    L_, gw = layer(catalog)
    run(L_, "query($n: Int) { hotelSearch(city: \"Rome\", startDate: \"2027-05-14\", nights: $n) { name } }", {"n": 3})
    assert gw.calls[0][1]["nights"] == 3


def test_long_query_boundary_is_exact(catalog):
    L_, _ = layer(catalog)
    ok = "{ services { name } }".ljust(4000)
    assert "errors" not in run(L_, ok)
    assert "longer than 4000" in run(L_, ok + " ")["errors"][0]["message"]


def test_variables_size_boundary(catalog):
    L_, _ = layer(catalog)
    q = "query($s: String) { services { name } x: usage @include(if: true) @skip(if: false) }"
    q = "query($s: String) { ask(question: $s) { status } }"
    assert "Variables" not in str(run(L_, q, {"s": "x" * 19_000}).get("errors"))
    assert "Variables" in run(L_, q, {"s": "x" * 21_000})["errors"][0]["message"]


def test_depth_and_counts_have_exact_edges():
    nest = lambda n: "{ " + "a { " * (n - 1) + "b" + " }" * (n - 1) + " }"
    check_limits(parse(nest(6)))
    with pytest.raises(GraphQLError):
        check_limits(parse(nest(7)))
    check_limits(parse(many_roots(8)))
    with pytest.raises(GraphQLError):
        check_limits(parse(many_roots(9)))
    wide = lambda n, tail="b": "{ a { " + " ".join(["b"] * n) + f" {tail} }} }}"
    check_limits(parse(wide(118)))                                   # a + 118 b + 1 = 120
    with pytest.raises(GraphQLError):
        check_limits(parse(wide(119)))


def test_typename_counts_as_a_field_but_not_as_a_root_request():
    check_limits(parse(many_roots(8, " __typename")))
    with pytest.raises(GraphQLError):
        check_limits(parse("{ a { " + " ".join(["b"] * 119) + " __typename } }"))
    check_limits(parse("query { ... on Query { " + " ".join(f"r{i}: x" for i in range(8)) + " __typename } }"))
    check_limits(parse("query { ...F } fragment F on Query { " + " ".join(f"r{i}: x" for i in range(8)) + " __typename }"))


def test_introspection_can_be_as_deep_as_it_needs():
    q = "{ __schema { types { fields { type { ofType { ofType { ofType { ofType { name } } } } } } } } }"
    check_limits(parse(q))


def test_inline_fragments_add_no_depth_and_fragments_do():
    wrapped = "{ " + "... on Query { " * 10 + "a { b } " + "}" * 10 + " }"
    check_limits(parse(wrapped))
    q = "query { ...F } fragment F on Query { " + "a { " * 5 + "b" + " }" * 5 + " }"
    check_limits(parse(q))                                             # 5 deep: fine
    with pytest.raises(GraphQLError):
        check_limits(parse("query { ...F } fragment F on Query { " + "a { " * 6 + "b" + " }" * 6 + " }"))


def test_endpoint_rejects_json_that_is_not_an_object(catalog):
    L_, _ = layer(catalog)
    c = TestClient(create_app(L_))
    assert c.post("/graphql", content=b'"query"').status_code == 400
    assert c.post("/graphql", content=b"5").status_code == 400


def test_endpoint_body_limit_is_a_little_over_the_query_limit(catalog):
    L_, _ = layer(catalog)
    c = TestClient(create_app(L_))
    assert c.post("/graphql", content=b'{"query": "{ services { name } }", "variables": {"s": "' + b"x" * 40_000 + b'"}}').status_code == 200
    assert c.post("/graphql", content=b'{"query": "{ services { name } }", "variables": {"s": "' + b"x" * 70_000 + b'"}}').status_code == 413


def test_endpoint_gives_variables(catalog):
    L_, gw = layer(catalog)
    c = TestClient(create_app(L_))
    c.post("/graphql", json={"query": "query($n:Int){ hotelSearch(city:\"Rome\", startDate:\"x\", nights:$n){name} }", "variables": {"n": 4}})
    assert gw.calls[0][1]["nights"] == 4


def test_schema_text_is_not_empty_and_has_descriptions(catalog):
    L_, _ = layer(catalog)
    c = TestClient(create_app(L_))
    text = c.get("/graphql/schema").text
    assert "hotelSearch" in text and "First night" in text


def test_argument_descriptions_are_kept_short():
    from src.graphql_layer.schema import describe
    assert len(describe("x" * 1000)) == 300 and describe(None) is None and describe("  a   b ") == "a b" and describe("") is None


# ---- generator ----------------------------------------------------------------------------------------------------

def test_enums_and_booleans_vary_across_requests():
    assert {Generator(0).make({"enum": ["a", "b", "c"]}, i) for i in range(40)} == {"a", "b", "c"}
    assert {Generator(0).make({"type": "boolean"}, i) for i in range(40)} == {True, False}


def test_free_maps_get_a_few_keys():
    for i in range(20):
        assert 2 <= len(Generator(i).make({"type": "object", "additionalProperties": {"type": "number"}}, "k")) <= 3
    assert Generator(0).make({"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": {"type": "number"}}, "k").keys() == {"a"}


def test_item_counts_are_capped_at_ten_even_for_huge_minimums():
    for i in range(10):
        assert len(Generator(i).make({"type": "array", "items": {"type": "string"}, "minItems": 50}, "k")) == 10


def test_number_bounds_in_every_style():
    cases = [({"type": "number", "minimum": 4, "maximum": 5, "exclusiveMinimum": False, "exclusiveMaximum": False}, lambda x: 4 <= x <= 5),
             ({"type": "number", "exclusiveMaximum": 0}, lambda x: x < 0),
             ({"type": "number", "maximum": -5}, lambda x: x <= -5),
             ({"type": "number", "exclusiveMinimum": 100}, lambda x: x > 100),
             ({"type": "number", "minimum": 0.001, "maximum": 0.002}, lambda x: 0.001 <= x <= 0.002),
             ({"type": "integer", "minimum": 1.5, "maximum": 2.5}, lambda x: x == 2),
             ({"type": "integer", "exclusiveMaximum": 0}, lambda x: x < 0),
             ({"type": "integer", "minimum": 7}, lambda x: x >= 7)]
    for schema, check in cases:
        for i in range(40):
            v = Generator(i).make(schema, "k")
            assert check(v), (schema, v)


def test_string_formats_look_right():
    f = lambda fmt: [Generator(i).make({"type": "string", "format": fmt}, "k") for i in range(10)]
    assert all(date.fromisoformat(x) for x in f("date"))
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z", x) for x in f("date-time"))
    assert all(uuid.UUID(x).version == 4 for x in f("uuid"))
    assert all(re.fullmatch(r"[a-z]+\d+@example\.com", x) for x in f("email"))
    assert all(x.startswith("https://example.com/") for x in f("uri")) and all(x.startswith("https://") for x in f("url"))
    assert all(len(x.split(".")) == 4 and all(0 < int(p) < 255 for p in x.split(".")) for x in f("ipv4"))


def test_short_strings_get_padded_and_long_ones_cut():
    for i in range(20):
        assert len(Generator(i).make({"type": "string", "minLength": 40}, "k")) >= 40
        assert len(Generator(i).make({"type": "string", "maxLength": 2}, "k")) <= 2


def test_any_of_prefers_a_real_type_over_null():
    for i in range(30):
        assert Generator(i).make({"anyOf": [{"type": "null"}, {"type": "integer"}]}, "k") is not None
        assert Generator(i).make({"oneOf": [{"type": "null"}, {"type": "string"}]}, "k") is not None
    assert Generator(0).make({"anyOf": [{"type": "null"}]}, "k") is None


def test_type_lists_skip_null_and_untyped_schemas_are_guessed():
    for i in range(10):
        assert isinstance(Generator(i).make({"type": ["null", "string"]}, "k"), str)
    assert isinstance(Generator(0).make({"properties": {"a": {"type": "integer"}}}, "k"), dict)
    assert isinstance(Generator(0).make({"items": {"type": "integer"}}, "k"), list)
    assert isinstance(Generator(0).make({"additionalProperties": {"type": "integer"}}, "k"), dict)
    assert isinstance(Generator(0).make({}, "k"), str)
    assert isinstance(Generator(0).make({"type": ["integer", "string"]}, "k"), int)


def test_all_of_merges_properties():
    v = Generator(0).make({"allOf": [{"properties": {"a": {"type": "integer"}}}, {"properties": {"b": {"type": "string"}}}]}, "k")
    assert set(v) == {"a", "b"}


def test_empty_things_compare_by_kind():
    assert compare_shapes({"a": None}, {"a": None}) == [] and compare_shapes({"a": True}, {"a": 1}) == ["answer.a: a boolean was expected, the invented answer has a number"]
    assert compare_shapes({"a": None}, {"a": "x"}) == ["answer.a: a null was expected, the invented answer has a string"]
    assert compare_shapes([[]], [[1]]) == []
    from src.mockgen import shape_of
    assert shape_of([[]]) == [[]] and shape_of([]) == []


def test_free_form_path_rules():
    assert free_form_paths({"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": {"type": "number"}}, "r") == set()
    assert free_form_paths({"type": "object", "additionalProperties": {"type": "number"}}, "r") == {"r"}
    assert free_form_paths({"type": "array", "items": {"type": "object", "additionalProperties": True}}, "r") == {"r[]"}
    assert compare_shapes({"x": 1}, {"y": "no"}, "r", {"r"}) == ["r.*: a number was expected, the invented answer has a string"]
    assert compare_shapes([{"a": 1}], [{"a": 1}], "r", {"r[]"}) == []
    assert compare_shapes([{"a": 1}], [{"b": 1}], "r", set()) != []


# ---- mock service ---------------------------------------------------------------------------------------------------

def spec_with(params, response_props, body=None, status="200", extra_op=None):
    op = {"operationId": "op", "x-capability": "t.op", "parameters": params, "responses": {status: _json({"type": "object", "properties": response_props})}}
    if body is not None:
        op["requestBody"] = body
    return {"openapi": "3.0.0", "info": {"title": "T"}, "paths": {"/t": {"get": op, **({"post": {**op, "operationId": "op2", "x-capability": "t.op2"}} if body is not None else {})}}}


def test_echo_by_concept_and_by_name_and_only_when_the_type_fits():
    doc = spec_with([_q("town", {"type": "string", "x-concept": "city"}), _q("flag", {"type": "boolean"})],
                    {"city": {"type": "string", "x-concept": "city"}, "town": {"type": "string"}, "flag": {"type": "integer"}, "other": {"type": "string"}})
    r = TestClient(build_mock_app(doc, "t")).get("/t", params={"town": "Rome", "flag": "true"}).json()
    assert r["city"] == "Rome" and r["town"] == "Rome" and r["flag"] is not True and r["other"] != "Rome"
    assert isinstance(r["flag"], int)


def test_integers_are_echoed_as_integers_not_booleans():
    doc = spec_with([_q("n", {"type": "integer"})], {"n": {"type": "integer"}})
    assert TestClient(build_mock_app(doc, "t")).get("/t", params={"n": "7"}).json()["n"] == 7


def test_optional_bodies_may_be_left_out():
    body = {"required": False, "content": {"application/json": {"schema": {"type": "object", "properties": {"qty": {"type": "integer"}}}}}}
    c = TestClient(build_mock_app(spec_with([], {"x": {"type": "string"}}, body), "t"))
    assert c.post("/t").status_code == 200 and c.post("/t", json={"qty": 1}).status_code == 200


def test_different_bodies_get_different_answers():
    c = TestClient(build_mock_app(SPEC, "shop"))
    a, b = c.post("/orders", json={"qty": 1}).json(), c.post("/orders", json={"qty": 2}).json()
    assert a != b and a == c.post("/orders", json={"qty": 1}).json()


def test_examples_can_be_turned_off_and_a_chaos_object_is_used():
    doc = spec_with([], {"n": {"type": "string", "default": "FIXED"}})
    assert TestClient(build_mock_app(doc, "t")).get("/t").json()["n"] == "FIXED"
    assert TestClient(build_mock_app(doc, "t", use_examples=False)).get("/t").json()["n"] != "FIXED"
    ch = Chaos()
    c = TestClient(build_mock_app(doc, "t", chaos=ch))
    c.get("/t")
    assert ch.calls == 1
    ch.set("error", status=500)
    assert c.get("/t").status_code == 500


def test_mock_docs_pages_are_off():
    c = TestClient(build_mock_app(SPEC, "shop"))
    assert c.get("/docs").status_code == 404 and c.get("/redoc").status_code == 404 and c.get("/openapi.json").status_code == 200


# ---- contract -----------------------------------------------------------------------------------------------------

def test_contract_only_asks_where_it_has_a_sample(world):
    assert asyncio.run(contract_report(world.apps, samples={})) == []
    rows = asyncio.run(contract_report({"hotels_a": world.apps["hotels_a"]}, samples={"hotel.search": {"city": "Lisbon"}}))
    assert rows == []                                                    # no start_date: cannot ask, so skipped


def test_contract_notes_when_the_two_disagree_about_the_status(world):
    rows = asyncio.run(contract_report({"hotels_a": world.apps["hotels_a"]},
                                       samples={"hotel.search": {"city": "Atlantis", "start_date": "2027-05-14"}}))
    assert len(rows) == 1 and not rows[0].ok and rows[0].real_status == 404 and rows[0].mock_status == 200
    assert rows[0].differences == ["search_hotels: real answered 404, mock 200"]


def test_contract_fills_path_values_and_skips_other_methods():
    doc = {"openapi": "3.0.0", "info": {"title": "T"}, "paths": {
        "/t/{tid}": {"get": {"operationId": "get_t", "x-capability": "t.get", "parameters": [_q("tid", {"type": "integer"}, True, "path")],
                             "responses": {"200": _json({"type": "object", "properties": {"tid": {"type": "integer"}}})}}},
        "/u": {"post": {"operationId": "post_u", "x-capability": "t.post", "requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}},
                        "responses": {"200": _json({"type": "object"})}}}}}
    rows = asyncio.run(contract_report({"t": build_mock_app(doc, "t")}, samples={"t.get": {"tid": 5}, "t.post": {}}))
    assert [(r.operation, r.ok) for r in rows] == [("get_t", True)]


# ---- more schema edge cases ------------------------------------------------------------------------------------

def cap_catalog(*ops):
    paths = {}
    for i, (cap, params, props, deprecated) in enumerate(ops):
        paths[f"/p{i}"] = {"get": {"operationId": f"op{i}", "x-capability": cap, "deprecated": deprecated, "parameters": params,
                                   "responses": {"200": _json({"type": "object", "properties": props})}}}
    cat = Catalog()
    cat.add(parse_spec({"openapi": "3.0.0", "info": {"title": "T"}, "paths": paths}, "svc"))
    return cat


def test_names_that_collide_get_numbered():
    cat = cap_catalog(("thing.get", [_q("start_date", {"type": "string"}), _q("startDate", {"type": "string"}), _q("start.date", {"type": "string"})],
                       {"a_b": {"type": "string"}, "aB": {"type": "string"}}, False))
    L_ = GraphQLLayer(FakeGateway(cat))
    f = L_.schema.query_type.fields["thingGet"]
    assert set(f.args) == {"startDate", "startDate2", "startDate3"}
    assert set(L_.schema.type_map["ThingGetResult"].fields) == {"aB", "aB2"}


def test_a_job_named_like_a_built_in_field_does_not_replace_it():
    cat = cap_catalog(("services", [], {"x": {"type": "string"}}, False), ("usage", [], {"x": {"type": "string"}}, False))
    L_ = GraphQLLayer(FakeGateway(cat))
    roots = L_.schema.query_type.fields
    assert {"services", "services2", "usage", "usage2"} <= set(roots)
    assert str(roots["services"].type).startswith("[ServiceInfo")


def test_deprecated_operations_are_left_out():
    cat = cap_catalog(("thing.get", [_q("a", {"type": "string"})], {"x": {"type": "string"}}, False),
                      ("thing.get", [_q("a", {"type": "string"}), _q("old_only", {"type": "string"})], {"x": {"type": "string"}}, True),
                      ("gone.get", [], {"x": {"type": "string"}}, True))
    L_ = GraphQLLayer(FakeGateway(cat))
    assert "goneGet" not in L_.schema.query_type.fields
    assert set(L_.schema.query_type.fields["thingGet"].args) == {"a"}


def test_result_fields_are_looked_up_by_their_shared_name(catalog):
    L_, _ = layer(catalog)
    r = run(L_, '{ hotelSearch(city: "Rome", startDate: "2027-05-14") { id name city stars rating pricePerNight nights totalPrice startDate } }')
    assert r["data"]["hotelSearch"][0]["id"] == "H1" and r["data"]["hotelSearch"][0]["pricePerNight"] == 50.0
    r = run(L_, '{ flightSearch(origin: "Madrid", destination: "Rome", date: "2027-05-14") { flightId priceEur durationMin } }')
    assert r["data"]["flightSearch"][0]["flightId"] == "F1"


def test_a_false_exclusive_maximum_alone_is_ignored():
    for i in range(30):
        assert Generator(i).make({"type": "number", "minimum": 3, "exclusiveMaximum": False}, "k") >= 3
        assert Generator(i).make({"type": "number", "minimum": 3, "exclusiveMinimum": False}, "k") >= 3


def test_arguments_from_every_service_of_a_job_are_offered():
    cat = cap_catalog(("thing.get", [_q("a", {"type": "string"})], {"x": {"type": "string"}}, False),
                      ("thing.get", [_q("a", {"type": "string"}), _q("extra", {"type": "integer"})], {"x": {"type": "string"}}, False))
    assert set(GraphQLLayer(FakeGateway(cat)).schema.query_type.fields["thingGet"].args) == {"a", "extra"}
