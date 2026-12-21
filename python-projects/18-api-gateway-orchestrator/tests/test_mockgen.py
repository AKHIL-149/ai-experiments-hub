import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from src.catalog import SpecError
from src.mockgen import Generator, build_mock_app, compare_shapes, free_form_paths, shape_of
from src.mockgen.contract import contract_report
from src.mockgen.generate import MAX_ITEMS, seed_for


def valid(schema, value):
    return not list(Draft202012Validator(schema).iter_errors(value))


G = Generator(7)


# ---- generator ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("schema", [
    {"type": "string"}, {"type": "string", "minLength": 30, "maxLength": 40}, {"type": "string", "maxLength": 3},
    {"type": "integer", "minimum": 5, "maximum": 5}, {"type": "integer", "minimum": 1, "maximum": 30},
    {"type": "integer", "exclusiveMinimum": 0, "maximum": 3}, {"type": "number", "exclusiveMinimum": 0},
    {"type": "number", "minimum": -5, "maximum": -1}, {"type": "number", "minimum": 0, "maximum": 0.001},
    {"type": "integer", "multipleOf": 7, "minimum": 1, "maximum": 100}, {"type": "number", "multipleOf": 0.25, "minimum": 1, "maximum": 9},
    {"type": "boolean"}, {"type": "null"}, {"enum": ["a", "b", 3]}, {"const": "fixed"},
    {"type": "string", "format": "date"}, {"type": "string", "format": "date-time"}, {"type": "string", "format": "uuid"},
    {"type": "string", "format": "email"}, {"type": "string", "format": "uri"}, {"type": "string", "format": "ipv4"},
    {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 3}}, {"type": "array", "items": {"type": "string"}, "minItems": 5, "maxItems": 5},
    {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 2}, "uniqueItems": True, "minItems": 2},
    {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "integer"}}, "required": ["a", "b"]},
    {"type": "object", "additionalProperties": {"type": "number"}},
    {"allOf": [{"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}, {"properties": {"b": {"type": "string"}}, "required": ["b"]}]},
    {"oneOf": [{"type": "integer"}, {"type": "string"}]}, {"anyOf": [{"type": "null"}, {"type": "boolean"}]},
    {"type": ["string", "null"]},
])
def test_values_fit_their_schema(schema):
    for i in range(25):
        v = Generator(i).make(schema, "k", i)
        assert valid(schema, v), (schema, v)


def test_same_request_same_answer_different_request_different_answer():
    s = {"type": "object", "properties": {"n": {"type": "integer", "minimum": 0, "maximum": 10**6}, "s": {"type": "string"}}}
    assert G.make(s, "op", 1) == G.make(s, "op", 1)
    assert Generator(7).make(s, "op", 1) == G.make(s, "op", 1)
    assert G.make(s, "op", 1) != G.make(s, "op", 2)
    assert Generator(8).make(s, "op", 1) != G.make(s, "op", 1)


def test_seed_for_is_stable_and_order_sensitive():
    assert seed_for(1, "a") == seed_for(1, "a") and seed_for(1, "a") != seed_for("a", 1)
    assert seed_for({"b": 1, "a": 2}) == seed_for({"a": 2, "b": 1})


def test_examples_and_defaults_are_used_unless_turned_off():
    assert G.make({"type": "string", "example": "Lisbon"}, "k") == "Lisbon"
    assert G.make({"type": "integer", "default": 3}, "k") == 3
    assert Generator(7, use_examples=False).make({"type": "string", "example": "Lisbon"}, "k") != "Lisbon"


def test_openapi_30_exclusive_bounds_are_honoured():
    for i in range(60):
        x = Generator(i).make({"type": "number", "minimum": 9, "maximum": 10, "exclusiveMinimum": True, "exclusiveMaximum": True}, "k")
        assert 9 < x < 10
        y = Generator(i).make({"type": "integer", "minimum": 1, "maximum": 3, "exclusiveMinimum": True, "exclusiveMaximum": True}, "k")
        assert y == 2
        z = Generator(i).make({"type": "integer", "minimum": 4, "maximum": 5, "exclusiveMinimum": False, "exclusiveMaximum": False}, "k")
        assert z in (4, 5)


def test_numbers_have_no_huge_or_silly_values():
    assert isinstance(G.make({"type": "integer"}, "k"), int) and not isinstance(G.make({"type": "integer"}, "k"), bool)
    x = G.make({"type": "number", "minimum": 0, "maximum": 1}, "k")
    assert round(x, 2) == x and 0 <= x <= 1


def test_arrays_are_small_and_capped():
    for i in range(30):
        assert 2 <= len(Generator(i).make({"type": "array", "items": {"type": "string"}}, "k")) <= 4
        assert len(Generator(i).make({"type": "array", "items": {"type": "string"}, "minItems": 50, "maxItems": 99}, "k")) <= MAX_ITEMS
    assert Generator(1).make({"type": "array", "items": {"type": "string"}, "maxItems": 0}, "k") == []


def test_unique_items_fill_up_when_the_range_allows():
    for i in range(30):
        v = Generator(i).make({"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 2}, "uniqueItems": True, "minItems": 2}, "k")
        assert sorted(v) == [1, 2]


def test_unique_items_are_unique():
    for i in range(20):
        v = Generator(i).make({"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 2}, "uniqueItems": True, "minItems": 4}, "k")
        assert len(v) == len(set(v))


def test_names_get_name_like_text():
    v = G.make({"type": "object", "properties": {"hotel_name": {"type": "string"}, "code": {"type": "string"}}}, "k")
    assert " " in v["hotel_name"] and v["hotel_name"].istitle() and " " not in v["code"]


def test_deep_schemas_stop():
    s: dict = {"type": "object", "properties": {"x": {"type": "string"}}}
    for _ in range(40):
        s = {"type": "object", "properties": {"child": s}}
    v = G.make(s, "k")
    depth = 0
    while isinstance(v, dict) and "child" in v:
        v, depth = v["child"], depth + 1
    assert depth <= 9


def test_garbage_schemas_do_not_crash():
    for s in (None, 5, [], "x", {}, {"type": 5}, {"type": "wat"}, {"properties": 5}, {"items": 5}, {"enum": []}, {"oneOf": []}, {"allOf": 5}, {"type": "array", "minItems": "x" if False else 1}):
        G.make(s, "k")


# ---- shapes ------------------------------------------------------------------------------------------------

def test_shape_of_kinds():
    assert shape_of({"b": 1, "a": [True, "x"], "n": None, "f": 1.5, "s": "t"}) == {"a": ["boolean"], "b": "number", "f": "number", "n": "null", "s": "string"}
    assert shape_of([]) == [] and shape_of([{"x": 1}, {"x": 2}]) == [{"x": "number"}]


def test_compare_shapes_words():
    assert compare_shapes({"a": 1}, {"a": 2}) == []
    assert compare_shapes({"a": 1}, {}) == ["answer: the invented answer lacks 'a'"]
    assert compare_shapes({}, {"z": 1}, "r") == ["r: the invented answer has an extra 'z'"]
    assert compare_shapes({"a": 1}, {"a": "x"}) == ["answer.a: a number was expected, the invented answer has a string"]
    assert compare_shapes({"a": {"b": 1}}, {"a": [1]}) == ["answer.a: a record was expected, the invented answer has a list"]
    assert compare_shapes([{"a": 1}], [{"a": 1, "b": 2}]) == ["answer[]: the invented answer has an extra 'b'"]
    assert compare_shapes([], [{"a": 1}]) == [] and compare_shapes([{"a": 1}], []) == []


def test_free_form_maps_compare_by_value_kind():
    schema = {"type": "object", "properties": {"rates": {"type": "object", "additionalProperties": {"type": "number"}}, "base": {"type": "string"}}}
    free = free_form_paths(schema, "r")
    assert free == {"r.rates"}
    assert compare_shapes({"rates": {"USD": 1.1}, "base": "EUR"}, {"rates": {"x0": 2.0, "x1": 3.0}, "base": "y"}, "r", free) == []
    assert compare_shapes({"rates": {"USD": 1.1}}, {"rates": {"x0": "no"}}, "r", free) == ["r.rates.*: a number was expected, the invented answer has a string"]
    assert compare_shapes({"rates": {}}, {"rates": {"x": 1}}, "r", free) == []
    arr = {"type": "array", "items": schema}
    assert free_form_paths(arr, "r") == {"r[].rates"}
    assert free_form_paths(None, "r") == set() and free_form_paths({"type": "object", "properties": {"a": {"type": "object"}}}, "r") == set()


# ---- the mock service --------------------------------------------------------------------------------------

def _json(schema):
    return {"description": "ok", "content": {"application/json": {"schema": schema}}}


def _q(name, schema, required=False, where="query"):
    return {"name": name, "in": where, "required": required, "schema": schema}


ITEM_ID = _q("item_id", {"type": "integer"}, True, "path")
ITEMS_SCHEMA = {"type": "array", "items": {"type": "object", "required": ["id", "city", "price"], "properties": {
    "id": {"type": "string"}, "city": {"type": "string", "x-concept": "city"},
    "price": {"type": "number", "minimum": 1, "maximum": 50}}}}
SPEC = {
    "openapi": "3.0.3", "info": {"title": "Shop", "version": "2"},
    "paths": {
        "/items": {"get": {"operationId": "list_items", "x-capability": "shop.items",
                           "parameters": [_q("city", {"type": "string", "x-concept": "city"}, True),
                                          _q("limit", {"type": "integer", "minimum": 1, "maximum": 5})],
                           "responses": {"200": _json(ITEMS_SCHEMA)}}},
        "/items/{item_id}": {
            "get": {"operationId": "get_item", "parameters": [ITEM_ID],
                    "responses": {"200": _json({"type": "object", "properties": {"item_id": {"type": "integer"}, "name": {"type": "string"}}})}},
            "delete": {"operationId": "remove_item", "parameters": [ITEM_ID], "responses": {"204": {"description": "gone"}}}},
        "/orders": {"post": {"operationId": "make_order",
                             "requestBody": {"required": True, "content": {"application/json": {"schema": {
                                 "type": "object", "required": ["qty"], "properties": {"qty": {"type": "integer", "minimum": 1}}}}}},
                             "responses": {"201": _json({"type": "object", "properties": {"order_id": {"type": "string"}}})}}},
    },
}


@pytest.fixture
def mock():
    return TestClient(build_mock_app(SPEC, "shop"))


def test_mock_answers_a_valid_request_with_data_that_fits(mock):
    r = mock.get("/items", params={"city": "Rome", "limit": 3})
    assert r.status_code == 200
    schema = SPEC["paths"]["/items"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert valid(schema, r.json()) and r.json()


def test_mock_is_repeatable_per_request(mock):
    a, b = mock.get("/items", params={"city": "Rome"}).json(), mock.get("/items", params={"city": "Rome"}).json()
    assert a == b and a != mock.get("/items", params={"city": "Oslo"}).json()
    assert TestClient(build_mock_app(SPEC, "shop", seed=1)).get("/items", params={"city": "Rome"}).json() != a


def test_mock_echoes_what_was_asked_for(mock):
    assert {x["city"] for x in mock.get("/items", params={"city": "Rome"}).json()} == {"Rome"}
    assert mock.get("/items/42").json()["item_id"] == 42


def test_mock_refuses_what_the_spec_refuses(mock):
    assert mock.get("/items").status_code == 422                                   # missing city
    assert mock.get("/items", params={"city": "Rome", "limit": 99}).status_code == 422
    assert mock.get("/items", params={"city": "Rome", "limit": "many"}).status_code == 422
    assert "unknown parameter" in mock.get("/items", params={"city": "Rome", "evil": "1"}).json()["detail"]
    assert mock.get("/items/abc").status_code == 422
    assert mock.get("/nothing").status_code == 404 and mock.put("/items").status_code == 405


def test_mock_accepts_text_numbers_like_the_gateway(mock):
    assert mock.get("/items", params={"city": "Rome", "limit": "2"}).status_code == 200


def test_mock_checks_request_bodies(mock):
    assert mock.post("/orders", json={"qty": 2}).status_code == 201
    assert mock.post("/orders", json={"qty": 0}).status_code == 422
    assert mock.post("/orders", json={}).status_code == 422
    assert mock.post("/orders").status_code == 422
    assert mock.post("/orders", content=b"nope", headers={"content-type": "application/json"}).status_code == 422
    assert mock.post("/orders", content=b'{"qty": 1, "x": "' + b"a" * 120_000 + b'"}').status_code == 413


def test_mock_uses_the_specs_success_status(mock):
    assert mock.post("/orders", json={"qty": 2}).status_code == 201
    r = mock.delete("/items/3")
    assert r.status_code == 204 and r.content == b""


def test_mock_serves_the_spec_and_health(mock):
    doc = mock.get("/openapi.json").json()
    assert doc["info"]["title"] == "Shop" and doc["servers"] == [{"url": "/"}] and set(doc["paths"]) == set(SPEC["paths"])
    assert SPEC["servers"] if "servers" in SPEC else True
    assert "servers" not in SPEC                                                  # the original was not changed
    assert mock.get("/health").json()["mock"] is True


def test_mock_has_the_chaos_switch_and_exempts_health_and_spec():
    app = build_mock_app(SPEC, "shop")
    c = TestClient(app)
    assert c.post("/_admin/chaos", json={"mode": "error", "status": 503}).json()["mode"] == "error"
    assert c.get("/items", params={"city": "Rome"}).status_code == 503
    assert c.get("/health").status_code == 200 and c.get("/openapi.json").status_code == 200 and c.get("/_admin/chaos").json()["mode"] == "error"
    assert c.post("/_admin/chaos", json={"mode": "bogus"}).status_code == 422
    assert c.post("/_admin/chaos", json={"mode": "ok"}).status_code == 200 and c.get("/items", params={"city": "Rome"}).status_code == 200


def test_mock_has_no_docs_pages_that_leak_nothing_extra(mock):
    assert mock.get("/docs").status_code == 404 and mock.get("/redoc").status_code == 404


def test_unsafe_or_unusable_specs_are_refused():
    for bad in (None, [], {}, {"openapi": "2.0"}, {"swagger": "2.0"}, {"openapi": "3.0.0", "paths": {}},
                {"openapi": "3.0.0", "paths": {"/x": {"get": {"operationId": "a b", "responses": {}}}}},
                {"openapi": "3.0.0", "paths": {"/x": {"get": {"operationId": "a", "responses": {"200": {"content": {"application/json": {"schema": {"$ref": "http://evil/x"}}}}}}}}}):
        with pytest.raises(SpecError):
            build_mock_app(bad, "x")
    with pytest.raises(SpecError):
        build_mock_app(SPEC, "Bad Name")


def test_mock_follows_local_refs():
    doc = {"openapi": "3.0.0", "info": {"title": "R"}, "paths": {"/p": {"get": {"operationId": "p", "responses": {"200": {"description": "x", "content": {
        "application/json": {"schema": {"$ref": "#/components/schemas/Thing"}}}}}}}},
        "components": {"schemas": {"Thing": {"type": "object", "properties": {"n": {"type": "integer", "minimum": 3, "maximum": 3}}}}}}
    assert TestClient(build_mock_app(doc, "r")).get("/p").json() == {"n": 3}


def test_echo_does_not_put_wrong_types_into_fields():
    doc = {"openapi": "3.0.0", "info": {"title": "R"}, "paths": {"/p": {"get": {"operationId": "p", "parameters": [{"name": "city", "in": "query", "schema": {"type": "string"}}],
           "responses": {"200": {"description": "x", "content": {"application/json": {"schema": {"type": "object", "properties": {
               "city": {"type": "integer"}}}}}}}}}}}
    assert isinstance(TestClient(build_mock_app(doc, "r")).get("/p", params={"city": "Rome"}).json()["city"], int)


def test_array_responses_with_a_missing_schema_still_work():
    doc = {"openapi": "3.0.0", "info": {"title": "R"}, "paths": {"/p": {"get": {"operationId": "p", "responses": {"200": {"description": "x"}}}}}}
    assert TestClient(build_mock_app(doc, "r")).get("/p").status_code == 200


# ---- against the real pretend services -------------------------------------------------------------------------

def test_every_pretend_service_can_be_mocked_and_has_the_same_shape(world):
    rows = asyncio.run(contract_report(world.apps))
    assert len(rows) == 8 and all(r.ok for r in rows), [(r.service, r.operation, r.differences) for r in rows if not r.ok]


def test_contract_report_flags_a_mock_that_differs(world, monkeypatch):
    import src.mockgen.contract as c
    real = c.build_mock_app

    def broken(doc, service, **kw):
        doc = json.loads(json.dumps(doc))
        for p in doc["paths"].values():
            for op in p.values():
                if isinstance(op, dict):
                    pass
        for sch in (doc.get("components") or {}).get("schemas", {}).values():
            if isinstance(sch.get("properties"), dict):
                sch["properties"].pop("city", None)
        return real(doc, service, **kw)
    monkeypatch.setattr(c, "build_mock_app", broken)
    rows = asyncio.run(contract_report({"hotels_a": world.apps["hotels_a"]}))
    assert rows and not rows[0].ok and "lacks 'city'" in rows[0].differences[0]


def test_contract_row_compares_status_too():
    from src.mockgen.contract import ContractRow
    assert ContractRow("s", "o", 200, 200, []).ok and not ContractRow("s", "o", 200, 422, []).ok and not ContractRow("s", "o", 200, 200, ["x"]).ok


def test_a_gateway_can_use_a_mock_instead_of_the_real_service(world, catalog):
    from src.catalog import Catalog, fetch_spec
    from src.gateway import Gateway

    async def go():
        mcat, clients = Catalog(), {}
        for n, app in world.apps.items():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://r") as rc:
                doc = (await rc.get("/openapi.json")).json()
            clients[n] = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_mock_app(doc, n)), base_url="http://m")
            mcat.add(await fetch_spec(clients[n], n))
        gw = Gateway(mcat)
        for n, c in clients.items():
            gw.add_service(n, c)
        res = await gw.call_capability("hotel.search", {"city": "Lisbon", "start_date": "2027-05-14", "nights": 2})
        for c in clients.values():
            await c.aclose()
        return res
    res = asyncio.run(go())
    assert res.ok and res.service == "hotels_a" and res.normalized and {"id", "name", "price_per_night", "total_price"} <= set(res.normalized[0])
