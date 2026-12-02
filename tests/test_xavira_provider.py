"""The Xavira provider against a fake network."""

import asyncio
import logging

import pytest

from app.providers import xavira_provider
from app.providers.image_base import ImageGenerationError, ImageGenerationRefused
from app.providers.xavira_provider import HttpResponse, XaviraImageProvider

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
HOST = "https://pub-abc123.r2.dev/x/gen.png"
KEY = "xav_live_SECRETKEY"


class FakeTransport:
    """Answers from a script: a list of (status, json) or raw bytes responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def request(self, method, url, *, headers=None, json=None, max_bytes=1_000_000):
        self.calls.append({"method": method, "url": url, "headers": headers or {}, "json": json})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, bytes):
            return HttpResponse(200, {}, item)
        if isinstance(item, HttpResponse):
            return item
        status, body = item
        return HttpResponse(status, {}, b"", body)


@pytest.fixture(autouse=True)
def no_polling_wait(monkeypatch):
    async def instant(seconds):
        return None

    monkeypatch.setattr(xavira_provider, "_sleep", instant)


def provider(transport, **kw):
    return XaviraImageProvider(api_key=KEY, transport=transport, **kw)


def run(coro):
    return asyncio.run(coro)


def done(**extra):
    return {"generation_id": "g1", "status": "completed", "output_url": HOST, "credits_remaining": 20, **extra}


def test_an_inline_result_is_downloaded_with_the_right_request():
    transport = FakeTransport((201, done()), PNG)
    data = run(provider(transport).generate_image("sitting, in a cafe", character_ref="chr-1234abcd"))

    assert data == PNG
    call = transport.calls[0]
    assert call["url"] == "https://api.xavira.ai/v1/images:generate"
    assert call["json"] == {
        "character_id": "chr-1234abcd",
        "prompt": "sitting, in a cafe",
        "resolution": "hd_portrait",
        "clothed_pose": True,  # dressed unless the caller says otherwise
    }
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert call["headers"]["Idempotency-Key"]


def test_a_slow_picture_is_polled_until_it_is_ready():
    pending = {"generation_id": "g1", "status": "pending"}
    transport = FakeTransport((202, pending), (200, {"status": "pending"}), (200, done()), PNG)

    assert run(provider(transport).generate_image("p", character_ref="chr-1234abcd")) == PNG
    assert [c["method"] for c in transport.calls] == ["POST", "GET", "GET", "GET"]
    assert transport.calls[1]["url"].endswith("/v1/generations/g1")


@pytest.mark.parametrize("state", ["failed", "cancelled", "timed_out"])
def test_a_failed_generation_is_an_error(state):
    transport = FakeTransport((202, {"generation_id": "g1", "status": "pending"}), (200, {"status": state}))
    with pytest.raises(ImageGenerationError):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))


def test_waiting_too_long_gives_up():
    now = [0.0]

    def clock():
        now[0] += 30
        return now[0]

    transport = FakeTransport(
        (202, {"generation_id": "g1", "status": "pending"}), *[(200, {"status": "pending"})] * 5
    )
    with pytest.raises(ImageGenerationError, match="too long"):
        run(provider(transport, max_wait=60, clock=clock).generate_image("p", character_ref="chr-1234abcd"))


def test_moderation_is_a_refusal_without_an_alert(caplog):
    transport = FakeTransport((422, {"error": {"code": "moderation_blocked", "message": "x"}}))
    with caplog.at_level(logging.WARNING), pytest.raises(ImageGenerationRefused):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.parametrize(
    "status,code,words",
    [
        (402, "insufficient_credits", "out of credit"),
        (401, "unauthorized", "key was rejected"),
        (404, "character_not_found", "image_character_id"),
    ],
)
def test_problems_only_the_operator_can_fix_raise_an_alert(caplog, status, code, words):
    transport = FakeTransport((status, {"error": {"code": code}}))
    with caplog.at_level(logging.ERROR), pytest.raises(ImageGenerationError):
        run(provider(transport).generate_image("SECRET PROMPT", character_ref="chr-1234abcd"))

    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(words in m for m in errors)
    assert all("SECRET PROMPT" not in m and KEY not in m for m in errors)


@pytest.mark.parametrize("status", [429, 500, 502])
def test_temporary_trouble_is_a_quiet_error(caplog, status):
    transport = FakeTransport((status, {"error": {"code": "rate_limited"}}))
    with caplog.at_level(logging.WARNING), pytest.raises(ImageGenerationError):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_network_trouble_is_an_error():
    import aiohttp

    transport = FakeTransport(aiohttp.ClientError("boom"))
    with pytest.raises(ImageGenerationError):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))


@pytest.mark.parametrize(
    "url",
    ["http://pub-abc.r2.dev/a.png", "https://evil.example.com/a.png", "https://r2.dev.evil.com/a.png", "file:///etc/passwd"],
)
def test_pictures_are_only_fetched_from_xaviras_storage(url):
    transport = FakeTransport((201, done(output_url=url)))
    with pytest.raises(ImageGenerationError):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))
    assert len(transport.calls) == 1  # nothing was downloaded


@pytest.mark.parametrize("payload", [b"<html>nope</html>", b"", b"x" * 20])
def test_a_download_that_is_not_a_picture_is_refused(payload):
    transport = FakeTransport((201, done()), payload)
    with pytest.raises(ImageGenerationError):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))


def test_a_character_id_is_required_and_so_is_a_key():
    with pytest.raises(ImageGenerationError):
        run(provider(FakeTransport()).generate_image("p"))
    with pytest.raises(ValueError):
        XaviraImageProvider(api_key="")


def test_low_balance_alerts_once_per_interval(caplog):
    now = [1000.0]
    transport = FakeTransport(*[(201, done(credits_remaining=3)), PNG] * 3)
    p = provider(transport, clock=lambda: now[0], low_balance=5)

    with caplog.at_level(logging.ERROR):
        run(p.generate_image("p", character_ref="chr-1234abcd"))
        run(p.generate_image("p", character_ref="chr-1234abcd"))
        assert len([r for r in caplog.records if "balance is low" in r.getMessage()]) == 1
        now[0] += xavira_provider.LOW_BALANCE_WARN_INTERVAL_SECONDS + 1
        run(p.generate_image("p", character_ref="chr-1234abcd"))
    assert len([r for r in caplog.records if "balance is low" in r.getMessage()]) == 2
    assert p.credits_remaining == 3


def test_a_healthy_balance_is_quiet(caplog):
    transport = FakeTransport((201, done(credits_remaining=500)), PNG)
    with caplog.at_level(logging.ERROR):
        run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))
    assert not caplog.records


# ---------------------------------------------------------------- failure logging

SECRET_PROMPT = "SECRET PROMPT about a person"
SECRET_URL_PART = "gen-private-path"
PRIVATE_URL = f"https://pub-abc123.r2.dev/{SECRET_URL_PART}/gen.webp?sig=TOPSECRET"


def failures(caplog):
    return [r.getMessage() for r in caplog.records if "Xavira image failed" in r.getMessage()]


def only_failure(caplog):
    (line,) = failures(caplog)
    return line


def attempt(transport, caplog, **kw):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ImageGenerationError) as info:
        run(provider(transport, **kw).generate_image(SECRET_PROMPT, character_ref="chr-1234abcd"))
    return info.value


def assert_nothing_sensitive(caplog):
    text = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (KEY, SECRET_PROMPT, SECRET_URL_PART, "TOPSECRET", "Bearer", "Authorization", "https://"):
        assert secret not in text, secret


def test_a_post_error_logs_status_and_code(caplog):
    error = attempt(FakeTransport((500, {"error": {"code": "internal_error", "message": SECRET_PROMPT}})), caplog)
    line = only_failure(caplog)
    assert "stage=create reason=http_status http=500 code=internal_error" in line
    assert (error.stage, error.reason) == ("create", "http_status")
    assert_nothing_sensitive(caplog)


def test_a_post_network_failure_is_split_into_timeout_and_network(caplog):
    import aiohttp

    attempt(FakeTransport(asyncio.TimeoutError()), caplog)
    assert "stage=create reason=request_timeout" in only_failure(caplog)
    caplog.clear()
    attempt(FakeTransport(aiohttp.ClientConnectionError("boom")), caplog)
    assert "stage=create reason=network" in only_failure(caplog)
    assert "ClientConnectionError" in only_failure(caplog)


@pytest.mark.parametrize("state", ["failed", "cancelled", "timed_out"])
def test_each_provider_failure_state_is_told_apart(caplog, state):
    transport = FakeTransport(
        (202, {"generation_id": "gen_42", "status": "pending"}),
        (200, {"status": "processing"}),
        (200, {"status": state, "error": {"code": "gpu_error", "message": SECRET_PROMPT}}),
    )
    error = attempt(transport, caplog)
    line = only_failure(caplog)
    assert f"stage=poll reason={state} http=200 code=gpu_error state={state} generation=gen_42 polls=2" in line
    assert error.reason == state
    assert_nothing_sensitive(caplog)


def test_our_own_deadline_is_not_a_provider_timeout(caplog):
    now = [0.0]

    def clock():
        now[0] += 30
        return now[0]

    transport = FakeTransport((202, {"generation_id": "g1", "status": "pending"}), *[(200, {"status": "pending"})] * 5)
    error = attempt(transport, caplog, max_wait=60, clock=clock)
    line = only_failure(caplog)
    assert "stage=poll reason=poll_deadline" in line and "state=pending" in line
    assert error.reason == "poll_deadline" and "too long" in str(error)


def test_a_poll_that_cannot_be_read_is_labelled_poll(caplog):
    attempt(FakeTransport((202, {"generation_id": "g1", "status": "pending"}), (503, {"error": {"code": "busy"}})), caplog)
    assert "stage=poll reason=http_status http=503 code=busy" in only_failure(caplog)


def test_a_poll_without_an_id_and_a_result_without_a_picture(caplog):
    attempt(FakeTransport((202, {"status": "pending"})), caplog)
    assert "stage=poll reason=no_generation_id" in only_failure(caplog)
    caplog.clear()
    attempt(FakeTransport((201, {"generation_id": "g1", "status": "completed"})), caplog)
    assert "stage=create reason=no_output" in only_failure(caplog)


def test_an_unexpected_status_word_is_never_echoed(caplog):
    attempt(FakeTransport((201, {"generation_id": "g1", "status": f"weird {SECRET_PROMPT}"})), caplog)
    line = only_failure(caplog)
    assert "state=unknown" in line
    assert_nothing_sensitive(caplog)


def test_the_generation_id_is_logged_for_recovery(caplog):
    attempt(FakeTransport((201, done(generation_id="gen_abc-123", output_url=PRIVATE_URL)), (404, {})), caplog)
    messages = [r.getMessage() for r in caplog.records]
    assert any("Xavira accepted the request" in m and "generation=gen_abc-123" in m for m in messages)
    assert "generation=gen_abc-123" in only_failure(caplog)


def test_a_download_http_error_logs_status_host_and_type(caplog):
    page = HttpResponse(403, {"Content-Type": "text/html; charset=utf-8"}, b"<html>denied</html>")
    attempt(FakeTransport((201, done(output_url=PRIVATE_URL)), page), caplog)
    line = only_failure(caplog)
    assert "stage=download reason=download_status http=403" in line
    assert "host=pub-abc123.r2.dev type=text/html bytes=19" in line
    assert_nothing_sensitive(caplog)


@pytest.mark.parametrize(
    "response,reason",
    [
        (HttpResponse(200, {"content-type": "image/webp"}, b""), "empty_body"),
        (HttpResponse(200, {"content-type": "text/html"}, b"<html>not a picture</html>"), "not_image"),
        (HttpResponse(302, {"Location": PRIVATE_URL}, b""), "download_status"),
    ],
)
def test_download_problems_are_told_apart(caplog, response, reason):
    attempt(FakeTransport((201, done(output_url=PRIVATE_URL)), response), caplog)
    assert f"stage=download reason={reason}" in only_failure(caplog)
    assert_nothing_sensitive(caplog)


def test_a_download_that_is_too_big_is_told_apart(caplog, monkeypatch):
    monkeypatch.setattr(xavira_provider, "MAX_IMAGE_BYTES", 10)
    attempt(FakeTransport((201, done(output_url=PRIVATE_URL)), HttpResponse(200, {}, PNG)), caplog)
    assert "stage=download reason=too_large" in only_failure(caplog)


def test_a_download_timeout_or_network_error_is_told_apart(caplog):
    import aiohttp

    attempt(FakeTransport((201, done(output_url=PRIVATE_URL)), asyncio.TimeoutError()), caplog)
    line = only_failure(caplog)
    assert "stage=download reason=request_timeout" in line and "host=pub-abc123.r2.dev" in line
    caplog.clear()
    attempt(FakeTransport((201, done(output_url=PRIVATE_URL)), aiohttp.ClientConnectionError("x")), caplog)
    assert "stage=download reason=network" in only_failure(caplog)
    assert_nothing_sensitive(caplog)


def test_a_foreign_host_is_logged_as_a_host_only(caplog):
    attempt(FakeTransport((201, done(output_url="https://evil.example.com/path/secret.png?sig=TOPSECRET"))), caplog)
    line = only_failure(caplog)
    assert "stage=download reason=bad_host" in line and "host=evil.example.com" in line
    assert "secret.png" not in line and "TOPSECRET" not in line


def test_a_success_logs_only_safe_numbers(caplog):
    caplog.set_level(logging.DEBUG)
    run(provider(FakeTransport((201, done(output_url=PRIVATE_URL)), PNG)).generate_image(SECRET_PROMPT, character_ref="chr-1234abcd"))
    assert not failures(caplog)
    assert any("Xavira picture ready" in r.getMessage() for r in caplog.records)
    assert_nothing_sensitive(caplog)


def test_the_error_messages_stay_fixed_sentences(caplog):
    error = attempt(FakeTransport((500, {"error": {"code": "x", "message": SECRET_PROMPT}})), caplog)
    assert str(error) == "Xavira returned status 500."


# ------------------------------------------------- malformed answers must not crash

ODD = [["failed"], {"x": 1}, 7, True, "", "WEIRD"]


@pytest.mark.parametrize("odd", ODD)
def test_an_odd_status_on_create_is_a_clean_error(caplog, odd):
    error = attempt(FakeTransport((201, {"generation_id": "g1", "status": odd, "output_url": HOST})), caplog)
    assert type(error) is ImageGenerationError
    assert "stage=create reason=no_output" in only_failure(caplog)
    assert "state=unknown" in only_failure(caplog) or "state=-" in only_failure(caplog)


@pytest.mark.parametrize("odd", [["failed"], {"x": 1}, 7])
def test_an_odd_status_while_polling_keeps_waiting_then_stops_cleanly(caplog, odd):
    now = [0.0]

    def clock():
        now[0] += 30
        return now[0]

    transport = FakeTransport((202, {"generation_id": "g1", "status": "pending"}), *[(200, {"status": odd})] * 5)
    error = attempt(transport, caplog, max_wait=60, clock=clock)
    assert error.reason == "poll_deadline"
    assert "state=unknown" in only_failure(caplog)


@pytest.mark.parametrize("error_field", ["boom", ["x"], 5, None, {"code": ["x"]}, {"code": 7}, {}])
def test_an_odd_error_field_is_a_clean_error(caplog, error_field):
    error = attempt(FakeTransport((500, {"error": error_field})), caplog)
    assert (error.stage, error.reason) == ("create", "http_status")
    assert "code=-" in only_failure(caplog)


def test_an_odd_error_field_does_not_break_the_special_cases(caplog):
    with pytest.raises(ImageGenerationRefused):
        run(provider(FakeTransport((422, {"error": "blocked"}))).generate_image("p", character_ref="chr-1234abcd"))
    with pytest.raises(ImageGenerationError):
        run(provider(FakeTransport((404, {"error": ["character_not_found"]}))).generate_image("p", character_ref="chr-1234abcd"))


@pytest.mark.parametrize("body", [[1, 2], "text", 5, None])
def test_a_json_answer_that_is_not_an_object_is_a_clean_error(caplog, body):
    error = attempt(FakeTransport((201, body)), caplog)
    assert type(error) is ImageGenerationError
    assert "stage=create reason=no_output" in only_failure(caplog)
    caplog.clear()
    error = attempt(FakeTransport((202, {"generation_id": "g1", "status": "pending"}), (200, body), (500, body)), caplog)
    assert type(error) is ImageGenerationError


@pytest.mark.parametrize("url", [["https://pub-a.r2.dev/x.png"], {"u": 1}, 5, True])
def test_an_odd_output_url_is_a_clean_error(caplog, url):
    error = attempt(FakeTransport((201, done(output_url=url))), caplog)
    assert type(error) is ImageGenerationError
    assert "reason=no_output" in only_failure(caplog)


@pytest.mark.parametrize("gid", [["g1"], {"a": 1}])
def test_an_odd_generation_id_is_a_clean_error(caplog, gid):
    error = attempt(FakeTransport((202, {"generation_id": gid, "status": "pending"})), caplog)
    assert error.reason == "no_generation_id"


# ------------------------------------------------------------ cut-off bodies


def test_a_cut_off_picture_download_is_its_own_reason(caplog):
    import aiohttp

    attempt(FakeTransport((201, done(output_url=PRIVATE_URL)), aiohttp.ClientPayloadError("cut")), caplog)
    line = only_failure(caplog)
    assert "stage=download reason=truncated" in line and "host=pub-abc123.r2.dev" in line
    assert_nothing_sensitive(caplog)


def test_a_cut_off_answer_from_the_api_is_its_own_reason(caplog):
    import aiohttp

    attempt(FakeTransport(aiohttp.ClientPayloadError("cut")), caplog)
    assert "stage=create reason=truncated" in only_failure(caplog)
    caplog.clear()
    attempt(FakeTransport((202, {"generation_id": "g1", "status": "pending"}), aiohttp.ClientPayloadError("cut")), caplog)
    assert "stage=poll reason=truncated" in only_failure(caplog)


def test_unclothed_requests_do_not_send_the_clothed_flag_and_never_a_pose():
    transport = FakeTransport((201, done()), PNG)
    run(provider(transport).generate_image("p", character_ref="chr-1234abcd", clothed=False))
    assert "clothed_pose" not in transport.calls[0]["json"]

    transport = FakeTransport((201, done()), PNG)
    run(provider(transport).generate_image("p", character_ref="chr-1234abcd"))
    body = transport.calls[0]["json"]
    assert body["clothed_pose"] is True
    assert set(body) == {"character_id", "prompt", "resolution", "clothed_pose"}  # no pose, no raw_prompt
