"""Step 7's evaluation: forecasts and suggestions on five synthetic people (seeds 7, 1, 2, 3, 4), with controls.

    PYTHONPATH=. python3 eval/run_forecast_eval.py [--out eval/results/forecast.json]

The rules were fixed in src/forecast/ before this was first run, and each control says beforehand what it should show:
  main          the nine daily metrics: which method is kept, by how much it beats the better baseline on the held-out weeks,
                and how often the 80% range held the truth there.
  null          reply_min and note_words were generated with no weekly or trend structure: no candidate should be kept.
  change        last_hour shifts on a planted day: the since-change model's change point should be within a week of it.
  suggest       the three pre-written comparisons as they are (nothing like them was planted, so none should be shown).
  injected      the same with two effects written into the day table (focus x0.5 and the first activity 1.5 h later on
                the weekday after a late night): both of those comparisons should be shown.
"""
import argparse
import contextlib
import io
import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SEEDS = [7, 1, 2, 3, 4]
ME = "maya@example.org"
NULL_METRICS = ["reply_min", "note_words"]


def make_db(folder: Path, seed: int) -> tuple[Path, dict]:
    from src.cli import main
    from src.synth.persona import generate
    person = folder / f"person{seed}"
    truth = generate(person, seed=seed)
    db = folder / f"seed{seed}.db"
    base = ["--db", str(db), "--tz", "Europe/Berlin", "import"]
    for args in (["chrome", str(person / "chrome" / "History")], ["git", str(person / "repo"), "--author", ME],
                 ["ics", str(person / "calendar.ics")], ["mbox", str(person / "mail.mbox"), "--me", ME], ["notes", str(person / "notes")]):
        with contextlib.redirect_stdout(io.StringIO()):
            code = main(base + args)
        if code != 0:
            raise SystemExit(f"import failed: {args[0]}")
    return db, truth


def inject(data):
    """Write two effects into the day table: on a weekday after a late night, half the focus time and a start 1.5 h later."""
    from src.forecast.suggest import LATE_HOUR
    d = data.days.copy()
    last = d["last_hour"].to_numpy(dtype=float)
    after = np.concatenate([[False], np.nan_to_num(last[:-1]) >= LATE_HOUR]) & (d["weekday"].to_numpy() < 5)
    d.loc[after, "focus_min"] = d.loc[after, "focus_min"] * 0.5
    d.loc[after, "first_hour"] = d.loc[after, "first_hour"] + 1.5
    data.days = d
    return data


def evaluate(seed: int, db: Path, truth: dict) -> dict:
    from src.core.db import connect
    from src.forecast import backtest, suggest
    from src.insights.metrics import build
    with contextlib.redirect_stdout(io.StringIO()):
        data = build(connect(str(db)))
    b = backtest.run(data, seed=0)
    main = [{"metric": r.metric, "kept": r.kept, "chosen": r.chosen, "gain": round(r.gain, 4), "wins": r.wins,
             "weeks": r.weeks_compared, "sign_p": round(r.sign_p, 4), "coverage": round(r.coverage, 4),
             "candidate_mae": round(r.heldout_mae[r.chosen], 4), "baseline_mae": round(r.baseline_heldout, 4)} for r in b.results]
    null = []
    for metric in NULL_METRICS:
        r, *_ = backtest.run_metric(data, metric, seed=0)
        null.append({"metric": metric, "kept": r.kept, "chosen": r.chosen, "gain": round(r.gain, 4), "coverage": round(r.coverage, 4)})
    planted = next(p for p in truth["patterns"] if p["id"] == "late_night_shift")
    from datetime import date, timedelta
    planted_day = date.fromisoformat(truth["start"]) + timedelta(days=planted["change_day"])
    last = next(r for r in b.results if r.metric == "last_hour")
    change = {"planted": str(planted_day), "found": str(last.change_day) if last.change_day else None,
              "within_a_week": last.change_day is not None and abs((last.change_day - planted_day).days) <= 7}
    _, items = suggest.suggest(data, seed=0)
    plain = [{"id": s.id, "status": s.status} for s in items]
    _, items = suggest.suggest(inject(data), seed=0)
    injected = [{"id": s.id, "status": s.status, "statement": s.statement} for s in items]
    return {"seed": seed, "main": main, "null": null, "change": change, "suggest": plain, "injected": injected}


def summary(runs: list[dict]) -> dict:
    main = [m for r in runs for m in r["main"]]
    null = [m for r in runs for m in r["null"]]
    inj = [s for r in runs for s in r["injected"] if s["id"] != "meetings_focus"]
    return {
        "kept": f"{sum(m['kept'] for m in main)} of {len(main)}",
        "median_gain_when_kept": round(float(np.median([m["gain"] for m in main if m["kept"]])), 4),
        "coverage_median": round(float(np.median([m["coverage"] for m in main])), 4),
        "coverage_range": [min(m["coverage"] for m in main), max(m["coverage"] for m in main)],
        "null_kept": f"{sum(m['kept'] for m in null)} of {len(null)}",
        "change_within_a_week": f"{sum(r['change']['within_a_week'] for r in runs)} of {len(runs)}",
        "suggestions_shown": f"{sum(s['status'] == 'shown' for r in runs for s in r['suggest'])} of {sum(len(r['suggest']) for r in runs)}",
        "injected_shown": f"{sum(s['status'] == 'shown' for s in inj)} of {len(inj)}",
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=HERE / "results" / "forecast.json")
    args = ap.parse_args(argv)
    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        for seed in SEEDS:
            t = time.time()
            db, truth = make_db(Path(tmp), seed)
            runs.append(evaluate(seed, db, truth))
            print(f"seed {seed}: {time.time() - t:.0f}s", file=sys.stderr)
    out = {"summary": summary(runs), "runs": runs}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
