"""Serve a mock of any OpenAPI spec file on this computer only:

    python -m src.mockgen path/to/spec.yaml --port 9200
    python -m src.mockgen --contract            # compare mocks of the six pretend services with the real ones
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import uvicorn
import yaml

from ..catalog.openapi import MAX_FILE_BYTES
from ..catalog.models import SpecError
from ..world import build_world
from .app import build_mock_app
from .contract import contract_report


def _load(path: str) -> dict:
    from pathlib import Path
    p = Path(path)
    if not p.is_file() or p.stat().st_size > MAX_FILE_BYTES:
        raise SpecError(f"{path} is not a file of a usable size")
    text = p.read_text(encoding="utf-8")
    return json.loads(text) if p.suffix.lower() == ".json" else yaml.safe_load(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", nargs="?", help="an OpenAPI 3 file (.json, .yaml)")
    ap.add_argument("--port", type=int, default=9200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--contract", action="store_true", help="check mocks against the six pretend services")
    a = ap.parse_args(argv)
    if a.contract:
        rows = asyncio.run(contract_report(build_world().apps, seed=a.seed))
        for r in rows:
            print(f"  {'ok  ' if r.ok else 'DIFF'} {r.service}.{r.operation}" + ("" if r.ok else ": " + "; ".join(r.differences)))
        print(f"{sum(r.ok for r in rows)} of {len(rows)} operations: the invented answer has the same shape as the real one")
        return 0 if all(r.ok for r in rows) else 1
    if not a.spec:
        ap.error("give a spec file, or --contract")
    try:
        app = build_mock_app(_load(a.spec), "mock", seed=a.seed)
    except (SpecError, OSError, ValueError, yaml.YAMLError) as e:
        print(f"Cannot make a mock: {e}", file=sys.stderr)
        return 2
    print(f"Mock of {app.state.spec.title!r} with {len(app.state.spec.operations)} operations on http://127.0.0.1:{a.port} (this computer only). Ctrl+C stops it.")
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
