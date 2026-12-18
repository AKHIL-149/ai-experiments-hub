"""Run the pretend world: six small web services, each on its own port, on this computer only.

    python -m src.world            # ports 9101-9106
    python -m src.world --list     # just show the ports
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal

import uvicorn

from . import SERVICES, build_world

HOST = "127.0.0.1"   # never reachable from other computers


class _Server(uvicorn.Server):
    """A server that leaves stop signals to us. With six servers in one process, each would
    install its own handler and only the last would ever hear Ctrl+C."""

    def install_signal_handlers(self) -> None:      # older uvicorn
        pass

    @contextlib.contextmanager
    def capture_signals(self):                      # newer uvicorn
        yield


async def serve_all() -> None:
    world = build_world()
    servers = [_Server(uvicorn.Config(world.apps[name], host=HOST, port=port, log_level="warning"))
               for name, (_b, port) in SERVICES.items()]

    def stop() -> None:
        for s in servers:
            s.should_exit = True

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop)
    await asyncio.gather(*(s.serve() for s in servers))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="show the services and ports, then stop")
    args = ap.parse_args()
    for name, (_b, port) in SERVICES.items():
        print(f"{name:10s} http://{HOST}:{port}  (spec: /openapi.json, docs: /docs)")
    if not args.list:
        print("Ctrl+C to stop.")
        try:
            asyncio.run(serve_all())
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
