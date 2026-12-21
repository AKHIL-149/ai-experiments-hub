"""    python -m src.webapp [--port 8018]      the demo page, on this computer only (127.0.0.1)"""
import argparse

import uvicorn

from .app import create_app


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8018)
    a = ap.parse_args(argv)
    print(f"Trip concierge on http://127.0.0.1:{a.port} (this computer only). Ctrl+C stops it.")
    uvicorn.run(create_app(), host="127.0.0.1", port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
