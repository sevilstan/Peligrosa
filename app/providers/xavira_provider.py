"""Xavira (api.xavira.ai) as the image provider.

Xavira keeps the face and body of each person (a "character" made once in its
dashboard); we only send the character_id and a short scene prompt. A request
either finishes at once (201) or returns 202 and is polled. The finished
picture is downloaded from Xavira's storage host (https only, host checked).

All HTTP goes through a small transport object so tests can fake it. Prompts,
pictures and the API key are never logged.
"""

import asyncio
import json as json_module
import logging
import re
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlparse

import aiohttp

from app.providers.image_base import (
    ImageGenerationError,
    ImageGenerationRefused,
    ImageProvider,
    image_extension,
)

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 15 * 1024 * 1024
POLL_INTERVAL_SECONDS = 2.0
LOW_BALANCE_WARN_INTERVAL_SECONDS = 6 * 3600
_STORAGE_HOST_SUFFIXES = (".r2.dev",)  # where Xavira serves pictures from
_FAILED_STATES = {"failed", "cancelled", "timed_out"}
_KNOWN_STATES = {"pending", "queued", "processing", "running", "completed"} | _FAILED_STATES
_UNSAFE = re.compile(r"[^A-Za-z0-9_.:/+-]")

# Tests replace this to avoid real waiting.
_sleep = asyncio.sleep


def _safe(value, limit: int = 40) -> str:
    """A short log token: letters, digits and _.:/+- only, never free text."""
    text = _UNSAFE.sub("", str(value or ""))[:limit]
    return text or "-"


def _state(status) -> str:
    if status is None:
        return "-"
    return status if isinstance(status, str) and status in _KNOWN_STATES else "unknown"


def _body(response) -> dict:
    """The JSON answer as a dict; anything else (list, text, nothing) is empty."""
    return response.json if isinstance(response.json, dict) else {}


def _error_code(data) -> str:
    error = data.get("error") if isinstance(data, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return _safe(code) if isinstance(code, str) else "-"


def _header(headers: dict, name: str) -> str:
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return _safe(str(value).split(";")[0].strip(), 60)
    return "-"


@dataclass
class _Trace:
    """What the log line says about one attempt (all of it safe to print)."""

    started: float
    generation: str = "-"
    http: int | str = "-"
    code: str = "-"
    state: str = "-"
    polls: int = 0


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict
    body: bytes
    json: dict | None = None


class IncompleteBody(aiohttp.ClientPayloadError):
    """The answer ended before the server's own announced length (a cut-off download)."""


_CHUNK = 64 * 1024


async def _read_body(response, max_bytes: int) -> bytes:
    """The whole body, read to the end in chunks, never more than max_bytes + 1 bytes.

    `content.read(n)` returns only what has arrived so far, so a picture that
    comes in several network chunks would be cut short. Here we read until the
    stream ends. A body longer than max_bytes stops at max_bytes + 1 bytes (the
    caller sees "too big" without us holding the rest in memory). When the
    server announced a Content-Length, a shorter body is an error, never a
    "successful" download.
    """
    body = bytearray()
    over_limit = False
    async for chunk in response.content.iter_chunked(_CHUNK):
        body += chunk
        if len(body) > max_bytes:
            del body[max_bytes + 1 :]
            over_limit = True
            break

    if over_limit or response.status in (204, 304):
        return bytes(body)
    encoding = (response.headers.get("Content-Encoding") or "identity").strip().lower()
    announced = response.headers.get("Content-Length")
    # With gzip/deflate the announced length is the compressed size and aiohttp
    # has already checked it while decompressing, so only compare plain bodies.
    if announced is not None and encoding == "identity":
        try:
            expected = int(announced)
        except ValueError:
            expected = None
        if expected is not None and expected != len(body):
            raise IncompleteBody(f"Expected {expected} bytes, got {len(body)}.")
    return bytes(body)


class AiohttpTransport:
    """The real network. One short-lived session per call keeps it simple."""

    def __init__(self, timeout: float = 60.0):
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    async def request(self, method, url, *, headers=None, json=None, max_bytes=1_000_000) -> HttpResponse:
        async with aiohttp.ClientSession(timeout=self.timeout) as session:
            async with session.request(
                method, url, headers=headers, json=json, allow_redirects=False
            ) as response:
                body = await _read_body(response, max_bytes)
                parsed = None
                if response.content_type == "application/json":
                    try:
                        parsed = json_module.loads(body)
                    except ValueError:
                        parsed = None
                return HttpResponse(response.status, dict(response.headers), body, parsed)


class XaviraImageProvider(ImageProvider):
    name = "xavira"

    @property
    def model(self) -> str:
        """What the ledger and the price lists call the model (the resolution when
        XAVIRA_MODEL is not set, as before)."""
        return self._model or self.resolution

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.xavira.ai",
        resolution: str = "hd_portrait",
        max_wait: float = 60.0,
        low_balance: int = 5,
        transport=None,
        clock=time.monotonic,
        model: str | None = None,
    ):
        if not api_key:
            raise ValueError("XAVIRA_API_KEY is required.")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.resolution = resolution
        self._model = (model or "").strip() or None
        self.max_wait = max_wait
        self.low_balance = low_balance
        self.transport = transport or AiohttpTransport(timeout=max_wait)
        self.clock = clock
        self.credits_remaining: int | None = None
        self._last_low_warning: float | None = None

    # ------------------------------------------------------------- public

    async def generate_image(
        self, prompt: str, character_ref: str | None = None, *, clothed: bool = True
    ) -> bytes:
        if not character_ref:
            raise ImageGenerationError("No Xavira character id for this character.", stage="create", reason="no_character_id")

        trace = _Trace(started=self.clock())
        body = {"character_id": character_ref, "prompt": prompt, "resolution": self.resolution}
        if clothed:
            body["clothed_pose"] = True  # Xavira is uncensored by default: stay dressed unless asked
        response = await self._call(
            "POST",
            "/v1/images:generate",
            trace,
            "create",
            json=body,
            extra_headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        data = _body(response)
        self._note_balance(data)
        trace.generation = _safe(data.get("generation_id"), 64)
        trace.state = _state(data.get("status"))
        logger.info("Xavira accepted the request: http=%s generation=%s state=%s", response.status, trace.generation, trace.state)

        if response.status == 202 or data.get("status") in ("pending", "processing", "running"):
            data = await self._wait_for(data, trace)

        url = data.get("output_url")
        trace.state = _state(data.get("status"))
        if data.get("status") != "completed" or not url or not isinstance(url, str):
            raise self._fail(trace, "create", "no_output", "Xavira returned no picture.")
        picture = await self._download(url, trace)
        logger.info(
            "Xavira picture ready: generation=%s polls=%d elapsed=%.1fs bytes=%d",
            trace.generation, trace.polls, self.clock() - trace.started, len(picture),
        )
        return picture

    # ------------------------------------------------------------ helpers

    def _headers(self, extra: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        headers.update(extra or {})
        return headers

    def _fail(self, trace: _Trace, stage: str, reason: str, message: str, **extra) -> ImageGenerationError:
        """Log one line saying where and why this attempt failed, return the error."""
        details = " ".join(f"{key}={value}" for key, value in extra.items())
        logger.warning(
            "Xavira image failed: stage=%s reason=%s http=%s code=%s state=%s generation=%s polls=%d elapsed=%.1fs %s",
            stage, reason, trace.http, trace.code, trace.state, trace.generation,
            trace.polls, self.clock() - trace.started, details,
        )
        return ImageGenerationError(message, stage=stage, reason=reason)

    async def _call(self, method, path, trace: _Trace, stage: str, *, json=None, extra_headers=None) -> HttpResponse:
        try:
            response = await self.transport.request(
                method, self.base_url + path, headers=self._headers(extra_headers), json=json
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise self._fail(trace, stage, "request_timeout", "Xavira could not be reached.", error=type(exc).__name__) from exc
        except aiohttp.ClientPayloadError as exc:
            raise self._fail(trace, stage, "truncated", "Xavira could not be reached.", error=type(exc).__name__) from exc
        except aiohttp.ClientError as exc:
            raise self._fail(trace, stage, "network", "Xavira could not be reached.", error=type(exc).__name__) from exc

        trace.http = response.status
        if response.status >= 400:
            trace.code = _error_code(_body(response))
            raise self._error_for(response, trace, stage)
        return response

    def _error_for(self, response: HttpResponse, trace: _Trace, stage: str) -> ImageGenerationError:
        status = response.status
        error = _body(response).get("error")
        code = error.get("code") if isinstance(error, dict) else ""
        code = code if isinstance(code, str) else ""

        if status == 422 or code in ("moderation_blocked", "output_blocked"):
            logger.info("Xavira declined the request: stage=%s http=%s code=%s", stage, status, trace.code)
            return ImageGenerationRefused("Xavira declined this request.", stage=stage, reason="refused")
        if status == 401:
            logger.error("Xavira key was rejected: check XAVIRA_API_KEY.")
        elif status == 402:
            logger.error("Xavira is out of credit: add credit now.")
        elif status == 404 and code == "character_not_found":
            logger.error("Xavira does not know a character id from the YAML: check image_character_id.")
        return self._fail(trace, stage, "http_status", f"Xavira returned status {status}.")

    async def _wait_for(self, data: dict, trace: _Trace) -> dict:
        generation_id = data.get("generation_id")
        if not generation_id or not isinstance(generation_id, (str, int)):
            raise self._fail(trace, "poll", "no_generation_id", "Xavira did not say which picture is being made.")

        deadline = self.clock() + self.max_wait
        while True:
            await _sleep(POLL_INTERVAL_SECONDS)
            response = await self._call("GET", f"/v1/generations/{generation_id}", trace, "poll")
            data = _body(response)
            self._note_balance(data)
            trace.polls += 1

            status = data.get("status")
            trace.state = _state(status)
            trace.code = _error_code(data)
            if status == "completed":
                return data
            if isinstance(status, str) and status in _FAILED_STATES:
                raise self._fail(trace, "poll", status, "Xavira could not make the picture.")
            if self.clock() >= deadline:
                raise self._fail(trace, "poll", "poll_deadline", "Xavira took too long.")

    async def _download(self, url: str, trace: _Trace) -> bytes:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        shown = _safe(host.lower(), 100)
        if parsed.scheme != "https" or not host.endswith(_STORAGE_HOST_SUFFIXES):
            logger.error("Xavira returned a picture link on an unexpected host.")
            raise self._fail(
                trace, "download", "bad_host", "The picture link is not on Xavira's storage.",
                host=shown, scheme=_safe(parsed.scheme, 10),
            )
        try:
            response = await self.transport.request(
                "GET", url, headers={}, max_bytes=MAX_IMAGE_BYTES
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise self._fail(
                trace, "download", "request_timeout", "The picture could not be downloaded.",
                host=shown, error=type(exc).__name__,
            ) from exc
        except aiohttp.ClientPayloadError as exc:
            raise self._fail(
                trace, "download", "truncated", "The picture could not be downloaded.",
                host=shown, error=type(exc).__name__,
            ) from exc
        except aiohttp.ClientError as exc:
            raise self._fail(
                trace, "download", "network", "The picture could not be downloaded.",
                host=shown, error=type(exc).__name__,
            ) from exc

        data = response.body
        trace.http = response.status
        seen = {"host": shown, "type": _header(response.headers, "content-type"), "bytes": len(data or b"")}
        if response.status != 200:
            raise self._fail(trace, "download", "download_status", "The download is not a picture.", **seen)
        if not data:
            raise self._fail(trace, "download", "empty_body", "The download is not a picture.", **seen)
        if len(data) > MAX_IMAGE_BYTES:
            raise self._fail(trace, "download", "too_large", "The download is not a picture.", **seen)
        if image_extension(data) is None:
            raise self._fail(trace, "download", "not_image", "The download is not a picture.", **seen)
        return data

    def _note_balance(self, data: dict) -> None:
        remaining = data.get("credits_remaining")
        if not isinstance(remaining, int):
            return
        self.credits_remaining = remaining
        if remaining >= self.low_balance:
            return
        now = self.clock()
        if self._last_low_warning is None or now - self._last_low_warning >= LOW_BALANCE_WARN_INTERVAL_SECONDS:
            self._last_low_warning = now
            logger.error("Xavira balance is low: %d credits left. Add credit soon.", remaining)
