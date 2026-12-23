"""Your own events: POST {"text": "..."} to http://127.0.0.1:8019/hook.

Only this computer can reach it. A web page open in your browser must not be able to post here either, so the
request has to say it is JSON (a browser asks permission first, and none is given) and name this computer as
the host. Set LIVE_PULSE_WEBHOOK_TOKEN to also require an X-Token header.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import socket
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import config
from .events import MAX_TEXT, Event

MAX_BODY = 10_000
MAX_WAITING = 1000


def make_app(queue: asyncio.Queue, port: int, token: str = "") -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def no(code: int, why: str) -> JSONResponse:
        return JSONResponse({"error": why}, status_code=code)

    @app.post("/hook")
    async def hook(request: Request):
        if request.headers.get("host", "") not in hosts:
            return no(403, "this only answers to 127.0.0.1 or localhost")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return no(415, "send JSON with Content-Type: application/json")
        if token and not hmac.compare_digest(request.headers.get("x-token", "").encode(), token.encode()):
            return no(401, "missing or wrong X-Token")
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return no(413, f"the limit is {MAX_BODY} bytes")
        try:
            data = json.loads(body)
            text = " ".join(data["text"].split())[:MAX_TEXT]
            label = data.get("label", "")
            lang = data.get("lang", "?")
            assert text and isinstance(label, str) and isinstance(lang, str)
        except Exception:
            return no(422, 'expected {"text": "...", "label": "optional", "lang": "optional"}')
        try:
            queue.put_nowait(Event("webhook", time.time(), lang[:3].lower() or "?", text, label[:40]))
        except asyncio.QueueFull:
            return no(429, "too many events at once; try again shortly")
        return JSONResponse({"accepted": True}, status_code=202)

    return app


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:      # Ctrl+C belongs to the whole program, not to this server
        pass

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class WebhookFeed:
    """Runs the little server and passes on what it receives, like any other feed."""

    def __init__(self, port: int = config.WEBHOOK_PORT, token: str = config.WEBHOOK_TOKEN) -> None:
        self.want, self.token = port, token
        self.port = port

    async def __call__(self, position=None):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", self.want))     # fails here, as an ordinary error, if the port is taken
        except OSError:
            sock.close()
            raise
        self.port = sock.getsockname()[1]
        queue: asyncio.Queue = asyncio.Queue(MAX_WAITING)
        server = _Server(uvicorn.Config(make_app(queue, self.port, self.token), log_level="warning", lifespan="off", ws="none"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    task.result()
                    raise ConnectionError("the webhook server stopped while starting")
                await asyncio.sleep(0.02)
            while not task.done():
                try:
                    yield None, await asyncio.wait_for(queue.get(), 1.0)
                except asyncio.TimeoutError:
                    yield None, None                # still listening
            raise ConnectionError("the webhook server stopped")
        finally:
            server.should_exit = True
            try:
                await asyncio.wait_for(task, 3)
            except BaseException:
                task.cancel()
            sock.close()
