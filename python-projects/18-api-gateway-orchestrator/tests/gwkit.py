"""Helpers for the gateway tests: a fake clock, a scripted fake service, and a small spec."""
import asyncio

import httpx

from src.catalog import Catalog, parse_spec
from src.gateway import Gateway, RetryPolicy


class FakeTime:
    """Time that only moves when the gateway sleeps, so waits cost nothing."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    async def sleep(self, s):
        self.sleeps.append(round(s, 6))
        self.now += s


SPEC = {
    "openapi": "3.0.3", "info": {"title": "Thing", "version": "1"},
    "paths": {
        "/thing": {"get": {"operationId": "get_thing", "x-capability": "thing.get", "parameters": [
            {"name": "q", "in": "query", "required": True, "schema": {"type": "string", "maxLength": 10}},
            {"name": "n", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 5}},
            {"name": "ratio", "in": "query", "schema": {"type": "number"}},
            {"name": "flag", "in": "query", "schema": {"type": "boolean"}}]}},
        "/things/{id}": {"get": {"operationId": "get_item", "parameters": [
            {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]}},
        "/things": {"post": {"operationId": "add_item", "requestBody": {"required": True, "content": {
            "application/json": {"schema": {"type": "object", "required": ["name"],
                                            "properties": {"name": {"type": "string"}}}}}}}},
    },
}


def catalog_of(*services, spec=None):
    cat = Catalog()
    for name in services or ("svc",):
        cat.add(parse_spec(spec or SPEC, name))
    return cat


def ok(data=None, **kw):
    return httpx.Response(200, json=data if data is not None else {"ok": True}, **kw)


class Script:
    """A fake service that answers from a list (the last answer repeats) and remembers what it was asked."""

    def __init__(self, *answers):
        self.answers = list(answers) or [ok()]
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        a = self.answers[min(len(self.requests) - 1, len(self.answers) - 1)]
        if isinstance(a, Exception):
            raise a
        return a(request) if callable(a) else a

    @property
    def count(self):
        return len(self.requests)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://svc")


def make(*handlers, retry=None, ft=None, services=None, **service_kw):
    """A gateway with service 'svc' backed by one fake per handler (several = replicas)."""
    ft = ft or FakeTime()
    gw = Gateway(catalog_of(*(services or ["svc"])), retry=retry or RetryPolicy(jitter=0),
                 clock=ft.clock, sleep=ft.sleep)
    gw.add_service("svc", [client(h) for h in handlers], **service_kw)
    return gw, ft


def run(coro):
    return asyncio.run(coro)
