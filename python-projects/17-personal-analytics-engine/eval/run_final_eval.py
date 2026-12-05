"""The final evaluation: everything on five synthetic people never used while building any step (seeds 11 to 15).

    PYTHONPATH=. python3 eval/run_final_eval.py [--out eval/results/final.json]

Seeds 7 and 1-4 were looked at while the detectors, forecasts and suggestions were tuned; these five were not generated
until every rule was fixed, so they say how the tool does on people it has not seen. The checks are the ones written in
earlier steps, unchanged:
  insights      the six planted patterns scored by src/insights/evaluate.py, findings about the two no-structure streams
                (false positives), the days off, and findings the key cannot account for.
  shuffled      the days shuffled whole (two shuffles a person, 199 permutations): nothing should pass.
  forecast      as in run_forecast_eval.py: methods kept and by how much on held-out weeks, the 80% ranges' coverage, no
                method kept on the no-structure streams, the planted change found within a week.
  suggest       the three comparisons as they are (none planted: none should be shown) and with two effects written in
                (both should be shown).
  export        the zip holds every event and every day of the database.
"""
import argparse
import csv
import io
import json
import sys
import tempfile
import time
import zipfile
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_forecast_eval import evaluate as forecast_eval, make_db, summary as forecast_summary  # noqa: E402

HERE = Path(__file__).resolve().parent
SEEDS = [11, 12, 13, 14, 15]
SHUFFLES = 2


def insights_eval(data, truth: dict) -> dict:
    from src.insights.detect import analyze
    from src.insights.evaluate import score
    from src.insights.metrics import METRICS
    report = analyze(data, n_perm=999, seed=0)
    sc = score(report, truth)
    cols = [m.name for m in METRICS]
    shuffled = []
    for r in range(SHUFFLES):
        order = np.random.default_rng(1000 + r).permutation(data.n_days)
        days = data.days.copy()
        days[cols] = data.days[cols].to_numpy()[order]
        rep = analyze(replace(data, days=days, hours={k: v[order] for k, v in data.hours.items()}), n_perm=199, seed=r)
        shuffled.append(sum(i.p is not None for i in rep.found))
    return {
        "planted": [{"id": c.id, "found": c.found, "detail": c.detail} for c in sc.planted],
        "known": [{"id": c.id, "found": c.found, "detail": c.detail} for c in sc.known],
        "false_positives": [i.id for i in sc.false_positives],
        "others": [i.id for i in sc.others],
        "found": sc.n_found, "tests": report.n_tests,
        "shuffled_findings": shuffled,
    }


def export_eval(db: Path) -> dict:
    from src.core.db import connect
    from src.export import Snapshot, bundle
    conn = connect(str(db))
    try:
        snap = Snapshot.read(conn)
        n_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    finally:
        conn.close()
    z = zipfile.ZipFile(io.BytesIO(bundle(snap, when="eval")))
    rows = lambda name: len(list(csv.DictReader(io.StringIO(z.read(name).decode()))))  # noqa: E731
    return {"events_in_db": n_events, "events_in_zip": rows("events.csv"), "days": snap.data.n_days, "days_in_zip": rows("days.csv"),
            "files": z.namelist(), "complete": rows("events.csv") == n_events and rows("days.csv") == snap.data.n_days}


def summary(runs: list[dict]) -> dict:
    planted = [c for r in runs for c in r["insights"]["planted"]]
    by_pattern = {}
    for c in planted:
        by_pattern.setdefault(c["id"], []).append(c["found"])
    return {
        "insights_planted_found": f"{sum(c['found'] for c in planted)} of {len(planted)}",
        "insights_by_pattern": {k: f"{sum(v)} of {len(v)}" for k, v in by_pattern.items()},
        "insights_false_positives": sum(len(r["insights"]["false_positives"]) for r in runs),
        "insights_unaccounted": [len(r["insights"]["others"]) for r in runs],
        "days_off_found": f"{sum(c['found'] for r in runs for c in r['insights']['known'])} of "
                          f"{sum(len(r['insights']['known']) for r in runs)}",
        "shuffled_runs_with_findings": f"{sum(n > 0 for r in runs for n in r['insights']['shuffled_findings'])} of {len(runs) * SHUFFLES}",
        **forecast_summary([r["forecast"] for r in runs]),
        "export_complete": f"{sum(r['export']['complete'] for r in runs)} of {len(runs)}",
    }


def main(argv=None) -> int:
    from src.core.db import connect
    from src.insights.metrics import build
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=HERE / "results" / "final.json")
    args = ap.parse_args(argv)
    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        for seed in SEEDS:
            t = time.time()
            db, truth = make_db(Path(tmp), seed)
            conn = connect(str(db))
            try:
                data = build(conn)
            finally:
                conn.close()
            runs.append({"seed": seed, "insights": insights_eval(data, truth), "forecast": forecast_eval(seed, db, truth),
                         "export": export_eval(db)})
            print(f"seed {seed}: {time.time() - t:.0f}s", file=sys.stderr)
    out = {"seeds": SEEDS, "summary": summary(runs), "runs": runs}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1, default=str) + "\n")
    print(json.dumps(out["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
