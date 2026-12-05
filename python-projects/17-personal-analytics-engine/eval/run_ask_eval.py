"""Score the question parsers on the development or the held-out questions.

    PYTHONPATH=. python eval/run_ask_eval.py --set test --parser rules
    PYTHONPATH=. python eval/run_ask_eval.py --set test --parser model --model qwen3:14b

It makes the synthetic person (seed 7) in a temporary folder, imports all five sources, asks every question and grades the
plan by what it computes (see src/ask/grade.py). The held-out file is checked against its hash first, so a run on it is a run
on the questions as they were frozen. Results are printed and, with --out, written as JSON.
"""
import argparse
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETS = {"dev": HERE / "ask_dev.json", "test": HERE / "ask_test.json"}
TEST_SHA256 = "8fe30c62fd86824e541868510ce22b0843dd2ff0b3caafaaaeb53ef8dfcca7a9"   # ask_test.json as frozen before any tuning
ME = "maya@example.org"


def make_db(folder: Path) -> Path:
    from src.cli import main
    from src.synth.persona import generate
    generate(folder / "person", seed=7)
    db = folder / "eval.db"
    base = ["--db", str(db), "--tz", "Europe/Berlin", "import"]
    person = folder / "person"
    for args in (["chrome", str(person / "chrome" / "History")], ["git", str(person / "repo"), "--author", ME],
                 ["ics", str(person / "calendar.ics")], ["mbox", str(person / "mail.mbox"), "--me", ME], ["notes", str(person / "notes")]):
        if main(base + args) != 0:
            raise SystemExit(f"import failed: {args[0]}")
    return db


def run(which: str, parser: str, model: str | None, out: Path | None) -> int:
    import contextlib
    import io

    from src.ask import grade, parse
    from src.ask.execute import Context
    from src.ask.llm import Ollama
    from src.core.db import connect
    from src.insights.metrics import build

    path = SETS[which]
    if which == "test" and hashlib.sha256(path.read_bytes()).hexdigest() != TEST_SHA256:
        raise SystemExit("ask_test.json is not the frozen file (its hash differs); a score on it would not be a held-out score")
    questions = grade.load(path)
    with tempfile.TemporaryDirectory() as tmp:
        with contextlib.redirect_stdout(io.StringIO()):
            db = make_db(Path(tmp))
        ctx = Context.of(build(connect(db)))
        last = ctx.data.days["date"].iloc[-1]
        client = Ollama(model=model) if parser == "model" else None
        plans, sources, errors, t0 = [], [], [], time.time()
        for q in questions:
            p = parse.understand(q["q"], ctx.today, ctx.first, last, parser=parser, client=client)
            plans.append(p.raw); sources.append(p.source); errors.append(p.error)
        seconds = (time.time() - t0) / len(questions)
        graded = grade.grade(questions, plans, ctx, errors)
    passed = sum(g.passed for g in graded)
    name = parser if parser == "rules" else f"model {client.model}"
    print(f"{which}: {name}: {passed} of {len(graded)} ({passed / len(graded):.0%}), {seconds:.1f} s per question")
    fell_back = sum(s.startswith("rules (") for s in sources)
    if fell_back:
        print(f"  {fell_back} questions were parsed by the rules because the model could not be reached")
    for g, s in zip(graded, sources):
        if not g.passed:
            print(f"  FAIL [{g.check}] {g.question}\n       {json.dumps(g.plan)} ({s}{': ' + g.error if g.error else ''})")
    if out:
        out.write_text(json.dumps({"set": which, "parser": name, "passed": passed, "total": len(graded),
                                   "seconds_per_question": round(seconds, 2),
                                   "questions": [{"q": g.question, "check": g.check, "passed": g.passed, "plan": g.plan,
                                                  "source": s, "error": g.error} for g, s in zip(graded, sources)]}, indent=1) + "\n")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", choices=sorted(SETS), default="dev")
    ap.add_argument("--parser", choices=["rules", "model"], default="rules")
    ap.add_argument("--model", help="Ollama model (default: PA_MODEL or llama3.1:8b)")
    ap.add_argument("--out", type=Path, help="write the graded answers here as JSON")
    a = ap.parse_args(argv)
    return run(a.set, a.parser, a.model, a.out)


if __name__ == "__main__":
    sys.exit(main())
