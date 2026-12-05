"""The `ask` command, and the question sets it is scored on."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from src.ask import grade, parse
from src.ask.execute import Context
from src.cli import main
from src.core.db import connect
from src.insights.metrics import build

EVAL = Path(__file__).resolve().parents[1] / "eval"


@pytest.fixture(scope="module")
def db(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("ask") / "a.db"
    base = ["--db", str(path), "--tz", "Europe/Berlin"]
    assert main(base + ["import", "chrome", str(out / "chrome" / "History")]) == 0
    assert main(base + ["import", "git", str(out / "repo"), "--author", "maya@example.org"]) == 0
    assert main(base + ["import", "ics", str(out / "calendar.ics")]) == 0
    assert main(base + ["import", "notes", str(out / "notes")]) == 0
    assert main(base + ["import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org"]) == 0
    return base


@pytest.fixture(scope="module")
def ctx(db):
    return Context.of(build(connect(db[1])))


def run(capsys, *args):
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# ------------------------------------------------------------------------------------------------- the command
def test_a_question_is_answered_with_how_it_was_understood(db, capsys):
    code, out, _ = run(capsys, *db, "ask", "How many commits did I make last week?")
    assert code == 0
    assert "Understood as: Total commits, 2026-05-11 to 2026-05-17 (last week; 7 days)" in out
    assert "Total commits: 18 (over 7 days)." in out and "'today' means 2026-05-24" in out
    assert "plan (" not in out                                   # only with --plan
    assert "measure" not in out and "18.00" not in out           # one number: the sentence says it, no table


def test_plan_table_and_evidence_on_request(db, capsys):
    code, out, _ = run(capsys, *db, "ask", "Which weekday do I have the most meetings?", "--plan", "--evidence", "--rows", "3")
    assert code == 0
    plan = json.loads(out.split("plan (rules): ", 1)[1].splitlines()[0])
    assert plan == {"kind": "measure", "measure": "meeting_min", "by": "weekday", "order": "most"}
    assert "Most: Wednesday, with 57 h 00 min" in out and "(7 rows, first 3)" in out and "evidence (140 rows, first 3):" in out


def test_today_can_be_chosen(db, capsys):
    _, out, _ = run(capsys, *db, "ask", "How many commits did I make last week?", "--today", "2026-03-15")
    assert "2026-03-02 to 2026-03-08 (last week; 7 days)" in out and "'today' means" not in out


def test_unsupported_questions_say_why(db, capsys):
    code, out, _ = run(capsys, *db, "ask", "What did my boss say about the launch?")
    assert code == 0 and "I cannot answer that from your traces: the text of emails and notes is never read." in out


@pytest.mark.parametrize("args, message", [
    (["--today", "yesterday"], "--today must be a date"),
    (["--rows", "0"], "--rows must be at least 1"),
])
def test_bad_options(db, capsys, args, message):
    code, _, err = run(capsys, *db, "ask", "commits?", *args)
    assert code == 1 and message in err


def test_a_question_about_days_without_data_is_an_error(db, capsys):
    code, _, err = run(capsys, *db, "ask", "How many commits in the last 5 days?", "--today", "2025-06-01")
    assert code == 1 and "there is no data from 2025-05-28 to 2025-06-01" in err


def test_an_empty_database_is_an_error(tmp_path, capsys):
    code, _, err = run(capsys, "--db", str(tmp_path / "e.db"), "ask", "commits?")
    assert code == 1 and "import a source first" in err


def test_the_model_must_be_local(db, capsys, monkeypatch):
    monkeypatch.setenv("PA_OLLAMA_URL", "http://example.com:11434")
    code, _, err = run(capsys, *db, "ask", "commits last week?", "--parser", "model")
    assert code == 1 and "not a local address" in err


def test_without_a_running_model_the_rules_answer_and_it_is_said(db, capsys, monkeypatch):
    monkeypatch.setenv("PA_OLLAMA_URL", "http://127.0.0.1:9")        # nothing listens on the discard port
    code, out, _ = run(capsys, *db, "ask", "How many commits did I make last week?", "--parser", "model")
    assert code == 0 and "the model could not be used (cannot reach Ollama" in out and "Total commits: 18" in out


def test_a_plan_that_cannot_be_run_is_shown_and_refused(db, capsys, monkeypatch):
    class Stubborn:
        def __init__(self, **_):
            pass

        def json(self, *a, **k):
            return {"kind": "measure", "measure": "commits", "limit": 4}
    monkeypatch.setattr("src.ask.llm.Ollama", Stubborn)
    code, out, err = run(capsys, *db, "ask", "commits?", "--parser", "model")
    assert code == 1 and 'plan (model (2nd try)): {"kind": "measure", "measure": "commits", "limit": 4}' in out
    assert "could not be turned into a plan that can be run: a limit needs a grouping" in err


# ------------------------------------------------------------------------------------------------- the question sets
def test_the_held_out_questions_are_the_frozen_ones():
    from eval.run_ask_eval import TEST_SHA256
    assert hashlib.sha256((EVAL / "ask_test.json").read_bytes()).hexdigest() == TEST_SHA256


@pytest.mark.parametrize("name", ["ask_dev.json", "ask_test.json"])
def test_every_accepted_plan_gives_an_answer(ctx, name):
    questions = grade.load(EVAL / name)
    assert len(questions) == {"ask_dev.json": 30, "ask_test.json": 40}[name]
    assert {q["check"] for q in questions} == {"value", "compare", "top", "rows", "set", "unsupported"}
    grade.expected_keys(questions, ctx)                 # raises if one does not


@pytest.mark.parametrize("name, passed", [("ask_dev.json", 30), ("ask_test.json", 35)])
def test_the_rules_score_what_the_readme_says(ctx, name, passed):
    questions = grade.load(EVAL / name)
    last = ctx.data.days["date"].iloc[-1]
    plans = [parse.understand(q["q"], ctx.today, ctx.first, last, parser="rules").raw for q in questions]
    assert sum(g.passed for g in grade.grade(questions, plans, ctx)) == passed


@pytest.mark.ollama
def test_live_model_answers_a_plain_question(db, capsys):
    """Needs Ollama running with the configured model: pytest -m ollama."""
    code, out, _ = run(capsys, *db, "ask", "How many commits did I make last week?", "--parser", "model", "--plan")
    assert code == 0 and "plan (model" in out and "Total commits: 18" in out


@pytest.mark.ollama
def test_live_model_scores_on_the_development_questions(ctx):
    from src.ask.llm import Ollama
    questions = grade.load(EVAL / "ask_dev.json")
    last = ctx.data.days["date"].iloc[-1]
    client = Ollama(model=os.environ.get("PA_MODEL"))
    plans = [parse.understand(q["q"], ctx.today, ctx.first, last, parser="model", client=client).raw for q in questions]
    assert sum(g.passed for g in grade.grade(questions, plans, ctx)) >= 18     # llama3.1:8b scored 20 of 30
