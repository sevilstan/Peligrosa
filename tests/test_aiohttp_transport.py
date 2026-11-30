"""The real aiohttp transport against a real local server (no mocks of the network)."""

import asyncio
import contextlib
import gzip
import io
import json
import os
import random
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from PIL import Image

from app.providers import xavira_provider
from app.providers.xavira_provider import AiohttpTransport, IncompleteBody, _read_body

BIG = random.Random(3).randbytes(300_000)  # more than one network chunk


def run(coro):
    return asyncio.run(coro)


@contextlib.asynccontextmanager
async def web_server(handler):
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@contextlib.asynccontextmanager
async def raw_server(reply):
    """`reply(writer)` writes whatever bytes it likes, then the connection is closed."""

    async def handle(reader, writer):
        try:
            await reader.readuntil(b"\r\n\r\n")
            await reply(writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.close()
        await server.wait_closed()


async def fetch(url, **kw):
    return await AiohttpTransport(timeout=kw.pop("timeout", 10)).request("GET", url, **kw)


def slow_pieces(data, size=16384, pause=0.01):
    async def send(response):
        for start in range(0, len(data), size):
            await response.write(data[start : start + size])
            await asyncio.sleep(pause)

    return send


# ------------------------------------------------------------- the bug itself


def test_a_big_body_that_arrives_in_pieces_is_returned_whole():
    async def handler(request):
        response = web.StreamResponse(headers={"Content-Type": "image/webp", "Content-Length": str(len(BIG))})
        await response.prepare(request)
        await slow_pieces(BIG)(response)
        return response

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/x", max_bytes=15 * 1024 * 1024)

    result = run(scenario())
    assert result.status == 200 and result.body == BIG  # the old code returned only the first piece


def test_a_chunked_body_without_content_length_is_returned_whole():
    async def handler(request):
        response = web.StreamResponse(headers={"Content-Type": "image/webp"})
        response.enable_chunked_encoding()
        await response.prepare(request)
        await slow_pieces(BIG)(response)
        await response.write_eof()
        return response

    async def scenario():
        async with web_server(handler) as base:
            result = await fetch(base + "/x", max_bytes=15 * 1024 * 1024)
            return result

    result = run(scenario())
    assert "Content-Length" not in result.headers and result.body == BIG


def test_a_real_picture_that_comes_in_pieces_decodes(tmp_path):
    out = io.BytesIO()
    Image.frombytes("RGB", (400, 400), random.Random(5).randbytes(400 * 400 * 3)).save(out, "WEBP", quality=80)
    data = out.getvalue()
    assert len(data) > 3 * 16384

    async def handler(request):
        response = web.StreamResponse(headers={"Content-Type": "image/webp", "Content-Length": str(len(data))})
        await response.prepare(request)
        await slow_pieces(data)(response)
        return response

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/p", max_bytes=15 * 1024 * 1024)

    body = run(scenario()).body
    Image.open(io.BytesIO(body)).load()  # no OSError


# --------------------------------------------------- cut-off bodies are errors


def test_a_connection_cut_before_content_length_is_an_error_not_a_picture():
    async def reply(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/webp\r\nContent-Length: 100000\r\n\r\n")
        writer.write(b"x" * 40_000)
        await writer.drain()

    async def scenario():
        async with raw_server(reply) as base:
            await fetch(base + "/x", max_bytes=15 * 1024 * 1024)

    with pytest.raises(aiohttp.ClientPayloadError):
        run(scenario())


def test_a_chunked_body_cut_off_without_its_last_chunk_is_an_error():
    async def reply(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/webp\r\nTransfer-Encoding: chunked\r\n\r\n")
        writer.write(b"9c40\r\n" + b"x" * 0x9C40 + b"\r\n")  # one chunk, then the connection just ends
        await writer.drain()

    async def scenario():
        async with raw_server(reply) as base:
            await fetch(base + "/x", max_bytes=15 * 1024 * 1024)

    with pytest.raises(aiohttp.ClientPayloadError):
        run(scenario())


class FakeContent:
    def __init__(self, *chunks):
        self.chunks = chunks

    async def iter_chunked(self, size):
        for chunk in self.chunks:
            yield chunk


def fake_response(chunks, headers=None, status=200):
    return SimpleNamespace(content=FakeContent(*chunks), headers=headers or {}, status=status)


def test_a_body_shorter_than_content_length_is_refused_even_without_an_aiohttp_error():
    with pytest.raises(IncompleteBody, match="Expected 100 bytes, got 40"):
        run(_read_body(fake_response([b"a" * 40], {"Content-Length": "100"}), 1000))


def test_a_body_longer_than_content_length_is_refused_too():
    with pytest.raises(IncompleteBody):
        run(_read_body(fake_response([b"a" * 60], {"Content-Length": "50"}), 1000))


def test_matching_odd_or_missing_lengths_are_accepted():
    assert run(_read_body(fake_response([b"ab", b"cd"], {"Content-Length": "4"}), 1000)) == b"abcd"
    assert run(_read_body(fake_response([b"abcd"], {}), 1000)) == b"abcd"
    assert run(_read_body(fake_response([b"abcd"], {"Content-Length": "not-a-number"}), 1000)) == b"abcd"
    assert run(_read_body(fake_response([], {"Content-Length": "0"}), 1000)) == b""
    assert run(_read_body(fake_response([], {"Content-Length": "10"}, status=204), 1000)) == b""


def test_a_compressed_body_is_not_compared_with_the_compressed_length():
    plain = json.dumps({"k": "v" * 5000}).encode()
    packed = gzip.compress(plain)

    async def reply(writer):
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\n"
            + f"Content-Length: {len(packed)}\r\n\r\n".encode()
            + packed
        )
        await writer.drain()

    async def scenario():
        async with raw_server(reply) as base:
            return await fetch(base + "/x")

    result = run(scenario())
    assert result.body == plain and result.json == {"k": "v" * 5000}


# ----------------------------------------------------------- memory is bounded


def test_a_body_over_the_limit_stops_at_limit_plus_one_byte():
    sent = []

    async def handler(request):
        response = web.StreamResponse(headers={"Content-Type": "image/webp"})
        response.enable_chunked_encoding()
        await response.prepare(request)
        try:
            for _ in range(200):  # up to 12.8 MB if nobody stops us
                await response.write(b"y" * 65536)
                sent.append(1)
                await asyncio.sleep(0)
        except ConnectionError:
            pass
        return response

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/x", max_bytes=100_000)

    result = run(scenario())
    assert len(result.body) == 100_001  # the caller sees "too big"; nothing more was kept
    assert len(sent) < 200  # and the download was cut off, not read to the end


def test_exactly_the_limit_is_still_a_normal_body():
    async def handler(request):
        return web.Response(body=b"z" * 1000, content_type="image/png")

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/x", max_bytes=1000)

    assert len(run(scenario()).body) == 1000


# ------------------------------------------------------ existing behaviour kept


def test_json_answers_are_still_parsed_and_status_is_kept():
    async def handler(request):
        return web.json_response({"status": "completed", "n": 1}, status=201)

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/v1/x")

    result = run(scenario())
    assert result.status == 201 and result.json == {"status": "completed", "n": 1}


def test_a_json_body_that_is_not_json_gives_no_parsed_value():
    async def handler(request):
        return web.Response(body=b"{broken", content_type="application/json")

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/x")

    assert run(scenario()).json is None


def test_redirects_are_not_followed():
    async def handler(request):
        if request.path == "/start":
            raise web.HTTPFound("/elsewhere")
        return web.Response(text="you should not get here")

    async def scenario():
        async with web_server(handler) as base:
            return await fetch(base + "/start")

    result = run(scenario())
    assert result.status == 302 and b"should not" not in result.body


def test_a_silent_server_hits_the_timeout():
    async def reply(writer):
        await asyncio.sleep(1)

    async def scenario():
        async with raw_server(reply) as base:
            await fetch(base + "/x", timeout=0.3)

    with pytest.raises((TimeoutError, asyncio.TimeoutError)):
        run(scenario())


def test_a_server_that_stalls_mid_body_hits_the_timeout_instead_of_returning_a_part():
    async def reply(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/webp\r\nContent-Length: 1000\r\n\r\n" + b"x" * 10)
        await writer.drain()
        await asyncio.sleep(1)

    async def scenario():
        async with raw_server(reply) as base:
            await fetch(base + "/x", timeout=0.4)

    with pytest.raises((TimeoutError, asyncio.TimeoutError)):
        run(scenario())
