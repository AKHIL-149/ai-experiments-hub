import asyncio
import socket

import httpx
import pytest

from src.webhook import MAX_BODY, WebhookFeed, make_app

JSON = {"content-type": "application/json"}


def client(queue, token="", port=8019):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app(queue, port, token)), base_url=f"http://127.0.0.1:{port}")


async def post(queue, content=b'{"text": "hi"}', headers=JSON, token=""):
    async with client(queue, token) as c:
        return await c.post("/hook", content=content, headers=headers)


async def test_an_event_is_taken():
    q = asyncio.Queue()
    r = await post(q, b'{"text": "  two \\n words ", "label": "build server", "lang": "EN"}')
    e = q.get_nowait()
    assert r.status_code == 202 and (e.source, e.text, e.origin, e.lang) == ("webhook", "two words", "build server", "en")
    assert abs(e.ts - __import__("time").time()) < 5


async def test_long_values_are_cut():
    q = asyncio.Queue()
    await post(q, ('{"text": "%s", "label": "%s"}' % ("x" * 900, "y" * 90)).encode())
    e = q.get_nowait()
    assert (len(e.text), len(e.origin), e.lang) == (500, 40, "?")


@pytest.mark.parametrize("body", [b"nonsense", b"[]", b"{}", b'{"text": ""}', b'{"text": "  "}', b'{"text": 5}',
                                  b'{"text": "a", "label": 5}', b'{"text": "a", "lang": null}'])
async def test_bad_bodies(body):
    q = asyncio.Queue()
    assert (await post(q, body)).status_code == 422 and q.empty()


@pytest.mark.parametrize("headers,code", [
    ({}, 415), ({"content-type": "text/plain"}, 415), ({"content-type": "application/x-www-form-urlencoded"}, 415),
    ({**JSON, "host": "evil.example:8019"}, 403), ({**JSON, "host": "127.0.0.1:9999"}, 403),
    ({"content-type": "application/json; charset=utf-8", "host": "localhost:8019"}, 202),
])
async def test_what_a_web_page_could_send_is_refused(headers, code):
    assert (await post(asyncio.Queue(), headers=headers)).status_code == code


async def test_a_browser_is_not_given_permission_to_post():
    async with client(asyncio.Queue()) as c:
        r = await c.options("/hook", headers={"origin": "http://evil.example", "access-control-request-method": "POST"})
    assert r.status_code == 405 and "access-control-allow-origin" not in r.headers


@pytest.mark.parametrize("given,code", [(None, 401), ("wrong", 401), ("s3cret", 202)])
async def test_the_token_when_one_is_set(given, code):
    headers = JSON if given is None else {**JSON, "x-token": given}
    assert (await post(asyncio.Queue(), headers=headers, token="s3cret")).status_code == code


async def test_limits():
    assert (await post(asyncio.Queue(), b'{"text": "%s"}' % (b"x" * MAX_BODY))).status_code == 413
    q = asyncio.Queue(1)
    assert (await post(q)).status_code == 202 and (await post(q)).status_code == 429


async def test_the_real_server_listens_only_on_this_computer_and_closes():
    feed = WebhookFeed(port=0, token="")
    stream = feed()
    assert await anext(stream) == (None, None)              # a quiet second still counts as listening
    async with httpx.AsyncClient() as c:
        r = await c.post(f"http://127.0.0.1:{feed.port}/hook", json={"text": "over the wire"})
    assert r.status_code == 202 and (await anext(stream))[1].text == "over the wire"
    await stream.aclose()
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", feed.port))                    # the port is free again


async def test_a_taken_port_is_an_ordinary_error():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        with pytest.raises(OSError):
            await anext(WebhookFeed(port=busy.getsockname()[1])())


async def test_stopping_is_prompt():
    stream = WebhookFeed(port=0, token="")()
    await anext(stream)
    started = asyncio.get_running_loop().time()
    await stream.aclose()
    assert asyncio.get_running_loop().time() - started < 2.0
