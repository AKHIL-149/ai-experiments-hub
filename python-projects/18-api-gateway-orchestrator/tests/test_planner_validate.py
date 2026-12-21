from datetime import date

import pytest

from src.planner import Plan, Ref, Step, plan_from_dict, validate_plan
from src.planner.plan import MAX_STEPS

HOTEL = {"city": "Lisbon", "start_date": "2026-12-25", "nights": 2}


def plan(*steps, constraints=None):
    return Plan("q", list(steps), constraints or {})


def problems(catalog, *steps, **kw):
    return validate_plan(plan(*steps), catalog, **kw)


def test_good_plans_pass(catalog):
    assert problems(catalog, Step("s1", "hotel.search", HOTEL)) == []
    assert problems(catalog, Step("s1", "weather.forecast", {"city": "Rome", "date": "2027-01-01"}),
                    Step("s2", "currency.rates", {})) == []
    assert problems(catalog, Step("s1", "hotel.search", {**HOTEL, "max_price_per_night": 120})) == []


def test_a_step_that_feeds_another(catalog):
    ref = Ref("s1", ("normalized", 0, "total_price"))
    assert problems(catalog, Step("s1", "hotel.search", HOTEL), Step("s2", "currency.convert", {"amount": ref, "from": "EUR", "to": "USD"})) == []


def test_a_tool_step_is_checked_against_its_operation(catalog):
    ok = Step("s1", "weather__get_forecast", {"city": "Rome", "date": "2027-01-01"}, kind="tool")
    assert problems(catalog, ok) == []
    assert any("no operation" in p for p in problems(catalog, Step("s1", "weather__nope", {}, kind="tool")))
    assert any("date" in p for p in problems(catalog, Step("s1", "weather__get_forecast", {"city": "Rome"}, kind="tool")))
    ref = Step("s2", "weather__get_forecast", {"city": "Rome", "date": Ref("s1", ("x",))}, kind="tool")
    assert problems(catalog, Step("s1", "weather__list_cities", {}, kind="tool"), ref) == []


def test_empty_and_oversized_plans(catalog):
    assert validate_plan(plan(), catalog) == ["the plan has no steps"]
    many = [Step(f"s{i}", "currency.rates", {}) for i in range(1, MAX_STEPS + 2)]
    assert any("most allowed" in p for p in validate_plan(plan(*many), catalog))
    assert validate_plan(plan(*many[:MAX_STEPS]), catalog) == []


@pytest.mark.parametrize("sid", ["", "x1", "s0", "s100", "S1", "1", "s1 "])
def test_step_ids_must_look_like_s1(catalog, sid):
    assert any("must look like" in p for p in problems(catalog, Step(sid, "currency.rates", {})))


def test_duplicate_ids(catalog):
    assert any("same id" in p for p in problems(catalog, Step("s1", "currency.rates", {}), Step("s1", "currency.rates", {})))


def test_unknown_things(catalog):
    assert any("nothing offers 'pool.clean'" in p for p in problems(catalog, Step("s1", "pool.clean", {})))
    assert any("kind must be" in p for p in problems(catalog, Step("s1", "hotel.search", HOTEL, kind="magic")))


@pytest.mark.parametrize("args,words", [
    ({"city": "Lisbon"}, "start_date"),                                        # named by meaning
    ({**HOTEL, "pool": True}, "pool"),
    ({**HOTEL, "nights": 0}, "nights"),
    ({**HOTEL, "nights": 31}, "nights"),
    ({**HOTEL, "nights": "many"}, "nights"),
    ({**HOTEL, "max_price_per_night": -5}, "max_price_per_night"),
])
def test_arguments_that_do_not_fit_are_named(catalog, args, words):
    ps = problems(catalog, Step("s1", "hotel.search", args))
    assert ps and words in ps[0] and ps[0].startswith("s1:")


def test_text_numbers_are_accepted_as_the_gateway_accepts_them(catalog):
    assert problems(catalog, Step("s1", "hotel.search", {**HOTEL, "nights": "2", "max_price_per_night": "300"})) == []


def test_every_problem_is_reported_not_just_the_first(catalog):
    ps = problems(catalog, Step("s1", "pool.clean", {}), Step("s2", "hotel.search", {"city": "x"}),
                  Step("s2", "weather.forecast", {"city": "Rome", "date": Ref("s9", ("a",))}))
    assert len(ps) >= 4


def convert(ref, sid="s2"):
    return Step(sid, "currency.convert", {"amount": ref, "from": "EUR", "to": "USD"})


@pytest.mark.parametrize("ref,words", [
    (Ref("s9", ("a",)), "not a step"),
    (Ref("s3", ("a",)), "does not come before"),        # a step that comes later
    (Ref("s2", ("a",)), "does not come before"),        # itself
    (Ref("s1", ()), "path"),
    (Ref("s1", tuple("abcdefg")), "path"),
    (Ref("s1", (True,)), "path"),
    (Ref("s1", (1.5,)), "path"),
])
def test_references_must_point_backwards_with_a_sane_path(catalog, ref, words):
    steps = [Step("s1", "hotel.search", HOTEL), convert(ref), Step("s3", "hotel.search", HOTEL)]
    assert any(words in p for p in validate_plan(plan(*steps), catalog))


def test_a_reference_stands_in_for_a_required_value_but_the_rest_is_still_checked(catalog):
    ref = Ref("s1", ("normalized", 0, "total_price"))
    first = Step("s1", "hotel.search", HOTEL)
    assert any("to" in p for p in problems(catalog, first, Step("s2", "currency.convert", {"amount": ref, "from": "EUR"})))
    assert any("amount" in p for p in problems(catalog, first, Step("s2", "currency.convert", {"from": "EUR", "to": "USD"})))
    assert any("from" in p or "nope" in p for p in problems(catalog, first, Step("s2", "currency.convert", {"amount": ref, "from": "EUR", "to": "USD", "nope": 1})))


def test_values_must_be_simple(catalog):
    assert any("simple value" in p for p in problems(catalog, Step("s1", "currency.convert", {"amount": object(), "from": "EUR", "to": "USD"})))
    assert any("simple value" in p for p in problems(catalog, Step("s1", "currency.convert", {"amount": {"a": {"b": {"c": {"d": {"e": 1}}}}}, "from": "EUR", "to": "USD"})))
    assert any("simple value" in p for p in problems(catalog, Step("s1", "currency.convert", {"amount": list(range(30)), "from": "EUR", "to": "USD"})))


def test_constraints_must_be_simple(catalog):
    p = Plan("q", [Step("s1", "currency.rates", {})], {"x": object()})
    assert any("constraints" in x for x in validate_plan(p, catalog))
    p = Plan("q", [Step("s1", "currency.rates", {})], {"budget_total_eur": 300, "display_currency": "USD"})
    assert validate_plan(p, catalog) == []


def test_dates_in_the_past_are_refused_when_today_is_known(catalog):
    today = date(2026, 12, 21)
    old = Step("s1", "hotel.search", {**HOTEL, "start_date": "2026-12-20"})
    assert any("in the past" in p and "start_date" in p for p in problems(catalog, old, today=today))
    assert problems(catalog, old) == []                                              # no today, no check
    assert problems(catalog, Step("s1", "hotel.search", {**HOTEL, "start_date": "2026-12-21"}), today=today) == []
    odd = Step("s1", "events.list", {"city": "Rome", "date_from": "2027-13-45", "date_to": "2027-14-01"})
    assert not any("past" in p for p in problems(catalog, odd, today=today))


def test_a_plan_survives_a_round_trip_through_json(catalog):
    import json
    p = plan(Step("s1", "hotel.search", HOTEL, "hotels"), Step("s2", "currency.convert", {"amount": Ref("s1", ("normalized", 0, "total_price")), "from": "EUR", "to": "USD"}),
             constraints={"budget_total_eur": 300})
    p.notes.append("a note")
    back = plan_from_dict(json.loads(json.dumps(p.to_dict())))
    assert back.to_dict() == p.to_dict() and isinstance(back.steps[1].args["amount"], Ref)
    assert validate_plan(back, catalog) == []


def test_things_that_look_like_a_reference_but_are_not():
    from src.planner.plan import ref_from_json
    assert ref_from_json({"ref": "s1"}) == {"ref": "s1"}
    assert ref_from_json({"ref": "s1", "path": ["a"], "extra": 1}) == {"ref": "s1", "path": ["a"], "extra": 1}
    assert ref_from_json({"ref": "s1", "path": "a"}) == Ref("s1", ("a",))
    assert ref_from_json(5) == 5


def test_the_step_limit_is_twelve():
    from src.planner.plan import MAX_STEPS as limit
    assert limit == 12


def test_constraints_and_arguments_can_hold_true_and_false_but_not_big_dicts(catalog):
    assert validate_plan(Plan("q", [Step("s1", "currency.rates", {})], {"flag": True, "other": False}), catalog) == []
    twenty = {f"k{i}": 1 for i in range(20)}
    assert validate_plan(Plan("q", [Step("s1", "currency.rates", {})], twenty), catalog) == []
    assert any("constraints" in p for p in validate_plan(Plan("q", [Step("s1", "currency.rates", {})], {**twenty, "k20": 1}), catalog))


def test_a_value_that_is_not_simple_is_reported_alone(catalog):
    ps = problems(catalog, Step("s1", "hotel.search", {**HOTEL, "city": object()}))
    assert len(ps) == 1 and "simple value" in ps[0]


def test_only_real_iso_dates_count_as_dates(catalog):
    today = date(2026, 12, 21)
    assert problems(catalog, Step("s1", "events.list", {"city": "20200101", "date_from": "2027-01-01", "date_to": "2027-01-02"}), today=today) == []


def test_a_tool_step_keeps_its_kind_through_json():
    d = {"question": "q", "steps": [{"id": "s1", "kind": "tool", "name": "a__b", "args": {}}]}
    assert plan_from_dict(d).steps[0].kind == "tool" and plan_from_dict({"steps": [{"id": "s1", "name": "x"}]}).steps[0].kind == "capability"


def test_a_reference_path_written_as_one_word_stays_one_word():
    from src.planner.plan import ref_from_json
    assert ref_from_json({"ref": "s1", "path": "total"}) == Ref("s1", ("total",))
