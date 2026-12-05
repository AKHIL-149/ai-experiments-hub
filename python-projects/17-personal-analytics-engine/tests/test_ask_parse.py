"""Turning questions into plans: the keyword rules, the model's side (with a stand-in model), and the local-only client."""
import json
from datetime import date

import httpx
import pytest

from src.ask import parse, rules
from src.ask.llm import LLMError, Ollama, _is_local

TODAY = date(2026, 5, 24)            # a Sunday
FIRST = date(2026, 1, 5)


# ------------------------------------------------------------------------------------------------- the keyword rules
@pytest.mark.parametrize("question, plan", [
    ("How many commits did I make last week?", {"kind": "measure", "measure": "commits", "period": {"type": "last_week"}}),
    ("Total time in meetings in February",
     {"kind": "measure", "measure": "meeting_min", "period": {"type": "month", "month": "2026-02"}}),
    ("What did I do in December?", {"kind": "unsupported", "reason": "the question does not name anything that is measured"}),
    ("Busiest week for commits?", {"kind": "measure", "measure": "commits", "by": "week", "order": "most"}),
    ("Show my commits per week", {"kind": "measure", "measure": "commits", "by": "week"}),
    ("My top 3 leisure sites last month",
     {"kind": "measure", "measure": "leisure_min", "by": "site", "order": "most", "limit": 3, "period": {"type": "last_month"}}),
    ("How many emails did I send between 1 and 15 March?",
     {"kind": "measure", "measure": "sent", "period": {"type": "range", "start": "2026-03-01", "end": "2026-03-15"}}),
    ("How many notes did I edit in the last 10 days?",
     {"kind": "measure", "measure": "notes", "period": {"type": "last_days", "n": 10}}),
    ("Commits in the past ten days", {"kind": "measure", "measure": "commits", "period": {"type": "last_days", "n": 10}}),
    ("Compare my work time in January and February",
     {"kind": "measure", "measure": "work_min", "period": {"type": "month", "month": "2026-01"},
      "compare": {"type": "month", "month": "2026-02"}}),
    ("Earliest start I've had on a weekday", {"kind": "measure", "measure": "first_hour", "stat": "min", "days": "weekdays"}),
    ("How much leisure time on weekends, per day?",
     {"kind": "measure", "measure": "leisure_min", "stat": "average", "days": "weekends"}),
    ("Commits on March 3rd", {"kind": "measure", "measure": "commits", "period": {"type": "day", "day": "2026-03-03"}}),
    ("Visits yesterday", {"kind": "measure", "measure": "visits", "period": {"type": "day", "day": "2026-05-23"}}),
    ("Any unusual days?", {"kind": "insights", "insight_kinds": ["day"]}),
    ("Did something change in my browsing?", {"kind": "insights", "insight_kinds": ["change"], "measure": "visits"}),
])
def test_rules(question, plan):
    assert rules.parse(question, TODAY) == plan


@pytest.mark.parametrize("question", ["What did I write in my journal?", "How much did I spend on groceries?",
                                      "Who did I meet with most?", "How many emails did I get yesterday?", "What will I do tomorrow?",
                                      "What was the subject of my last email?"])
def test_rules_say_unsupported(question):
    assert rules.parse(question, TODAY)["kind"] == "unsupported"


def test_weeks_count_as_seven_days_and_received_mail_is_refused_for_that_reason():
    assert rules.parse("Commits in the last 2 weeks", TODAY)["period"] == {"type": "last_days", "n": 14}
    assert rules.parse("Did I receive much mail last week?", TODAY) == \
        {"kind": "unsupported", "reason": "received mail is kept but not counted as anything you did"}


def test_a_month_without_a_year_is_the_latest_one_not_after_today():
    assert rules._month("may", TODAY) == "2026-05" and rules._month("june", TODAY) == "2025-06"
    assert rules._month("dec", date(2026, 12, 1)) == "2026-12"


# ------------------------------------------------------------------------------------------------- the model's side
class FakeModel:
    """Answers with the plans it was given, in turn, and keeps what it was sent."""
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def json(self, system, messages, schema, max_tokens=400):
        self.calls.append((system, messages, schema))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def ask(client, question="How many commits last week?"):
    return parse.understand(question, TODAY, FIRST, TODAY, parser="model", client=client)


def test_a_good_plan_is_taken_on_the_first_try():
    m = FakeModel({"kind": "measure", "measure": "commits", "period": {"type": "last_week"}})
    p = ask(m)
    assert p.source == "model" and p.plan.measure == "commits" and len(m.calls) == 1
    system, messages, schema = m.calls[0]
    assert "Today is 2026-05-24 (Sunday). The data covers 2026-01-05 to 2026-05-24." in system
    assert messages[-1] == {"role": "user", "content": "How many commits last week?"} and schema is parse.SCHEMA


def test_a_refused_plan_is_sent_back_with_the_reason_once():
    m = FakeModel({"kind": "measure", "measure": "commits", "limit": 3}, {"kind": "measure", "measure": "commits"})
    p = ask(m)
    assert p.source == "model (2nd try)" and p.plan is not None and p.error == ""
    retry = m.calls[1][1]
    assert retry[:-2] == m.calls[0][1]                       # the examples and the question are still there
    assert retry[-2] == {"role": "assistant", "content": json.dumps({"kind": "measure", "measure": "commits", "limit": 3})}
    assert "That plan was refused: a limit needs a grouping" in retry[-1]["content"] and "How many commits last week?" in retry[-1]["content"]
    m2 = FakeModel({"kind": "measure", "measure": "commits", "limit": 3}, {"kind": "measure"})
    p2 = ask(m2)
    assert p2.plan is None and "does not say what to measure" in p2.error and len(m2.calls) == 2


def test_without_a_model_the_rules_answer_and_say_so():
    p = ask(FakeModel(LLMError("cannot reach Ollama")))
    assert p.source == "rules (model unavailable)" and p.plan.measure == "commits" and p.error == "cannot reach Ollama"
    assert parse.understand("Commits last week?", TODAY, FIRST, TODAY, parser="rules").source == "rules"


def test_clean_drops_empty_fields_and_mends_two_slips():
    assert parse._clean({"kind": "measure", "measure": "commits", "stat": None, "insight_kinds": [], "reason": "x",
                         "period": {"type": "last_week", "n": None, "month": ""}, "compare": {"type": "all"}}) == \
        {"kind": "measure", "measure": "commits", "period": {"type": "last_week"}}
    assert parse._clean({"kind": "unsupported", "measure": "sent", "reason": ""}) == \
        {"kind": "unsupported", "reason": "it is outside what is recorded"}
    assert parse._clean({"kind": "measure", "measure": "work_min", "stat": "max", "by": "weekday"}) == \
        {"kind": "measure", "measure": "work_min", "by": "weekday", "order": "most"}
    assert parse._clean({"kind": "measure", "measure": "commits", "stat": "min", "by": "week"}) == \
        {"kind": "measure", "measure": "commits", "by": "week", "order": "least"}
    assert parse._clean({"kind": "measure", "measure": "commits", "stat": "min", "by": "week", "order": "least",
                         "compare": {"type": "last_month"}}) == {"kind": "measure", "measure": "commits", "by": "week", "order": "least"}
    assert parse._clean({"kind": "measure", "measure": "commits", "by": "none", "limit": 3}) == \
        {"kind": "measure", "measure": "commits", "by": "none"}


def test_the_examples_are_valid_plans_written_in_the_schema_order():
    order = list(parse.SCHEMA["properties"])
    msgs = parse._messages("q?")
    for (question, plan), (user, assistant) in zip(parse.EXAMPLES, zip(msgs[0::2], msgs[1::2])):
        assert user == {"role": "user", "content": question}
        keys = list(json.loads(assistant["content"]))
        assert keys == sorted(keys, key=order.index) and json.loads(assistant["content"]) == plan
        parse.plan_from_json(plan)


# ------------------------------------------------------------------------------------------------- the client
@pytest.mark.parametrize("url, local", [("http://localhost:11434", True), ("http://127.0.0.1:11434", True),
                                        ("http://[::1]:11434", True), ("http://127.8.0.1", True),
                                        ("http://example.com:11434", False), ("http://10.0.0.5:11434", False),
                                        ("http://localhost.evil.com", False), ("http://0.0.0.0:11434", False)])
def test_only_this_computer_is_accepted(url, local):
    assert _is_local(url) is local
    if not local:
        with pytest.raises(LLMError, match="must run on this computer"):
            Ollama(url=url)


def test_the_address_may_come_from_the_environment_and_is_checked_too(monkeypatch):
    monkeypatch.setenv("PA_OLLAMA_URL", "http://example.com")
    with pytest.raises(LLMError):
        Ollama()
    monkeypatch.setenv("PA_OLLAMA_URL", "http://127.0.0.1:9/")
    monkeypatch.setenv("PA_MODEL", "tiny")
    o = Ollama()
    assert o.url == "http://127.0.0.1:9" and o.model == "tiny"


class Answer:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def post_returning(monkeypatch, answer):
    sent = {}

    def fake_post(url, json, timeout):
        sent.update(url=url, body=json, timeout=timeout)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(httpx, "post", fake_post)
    return sent


def test_the_request_is_deterministic_and_asks_for_the_schema(monkeypatch):
    sent = post_returning(monkeypatch, Answer(200, {"message": {"content": '{"kind": "insights"}'}}))
    assert Ollama(model="m").json("SYS", "hello", {"type": "object"}) == {"kind": "insights"}
    b = sent["body"]
    assert sent["url"] == "http://localhost:11434/api/chat" and b["model"] == "m" and b["format"] == {"type": "object"}
    assert b["messages"] == [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hello"}]
    assert b["options"]["temperature"] == 0 and b["options"]["seed"] == 0 and b["think"] is False and b["stream"] is False


@pytest.mark.parametrize("answer, message", [
    (httpx.ConnectError("refused"), "cannot reach Ollama"),
    (httpx.ReadTimeout("slow"), "longer than"),
    (httpx.RemoteProtocolError("bad"), "request to Ollama failed"),
    (Answer(404, {}), "ollama pull m"),
    (Answer(500, {}), "HTTP 500"),
    (Answer(200, ValueError("not json")), "did not answer with JSON"),
    (Answer(200, {"message": {"content": "plan: commits"}}), "did not answer with JSON"),
    (Answer(200, {"message": {"content": "[1, 2]"}}), "not an object"),
    (Answer(200, {"error": "x"}), "did not answer with JSON"),
])
def test_every_failure_becomes_a_plain_error(monkeypatch, answer, message):
    post_returning(monkeypatch, answer)
    with pytest.raises(LLMError, match=message):
        Ollama(model="m").json("s", "q", {})
