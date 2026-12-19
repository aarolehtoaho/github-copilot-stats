import asyncio
import traceback
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.utils import format_datetime

import httpx
import pytest
from pydantic import SecretStr

from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.personal_billing.client import API_VERSION, BillingClient

TOKEN = "private-test-token"
NOW = datetime(2026, 12, 19, 15, 0, tzinfo=UTC)


class StubTransport(httpx.AsyncBaseTransport):
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.closed = False

    async def handle_async_request(self, request):
        self.requests.append(request)
        assert request.url.host == "api.github.com"
        assert request.url.scheme == "https"
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    async def aclose(self):
        self.closed = True


def client_for(transport, delays, **kwargs):
    async def sleep(seconds):
        delays.append(seconds)

    return BillingClient(
        SecretStr(TOKEN), transport=transport, sleep=sleep, clock=lambda: NOW, **kwargs
    )


def assert_sanitized(error, code):
    assert error.value.code == code
    assert str(error.value) == code.value
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__
    rendered = "".join(traceback.format_exception(error.value))
    for secret in (TOKEN, "sensitive-body", "https://api.github.com/octocat"):
        assert secret not in rendered
    for secret in (TOKEN, "sensitive-body", "https://", "octocat"):
        assert secret not in str(error.value)
        assert secret not in repr(error.value)


@pytest.mark.parametrize(
    ("report_type", "suffix"),
    [
        ("ai_credit", "ai_credit/usage"),
        ("premium_request", "premium_request/usage"),
        ("usage", "usage"),
    ],
)
def test_exact_routes_headers_queries_and_no_hidden_calls(report_type, suffix):
    async def run():
        transport = StubTransport(httpx.Response(200, json={"usageItems": []}))
        delays = []
        async with client_for(transport, delays) as client:
            assert await client.get_report("Octo-Cat", report_type, 2026, 12) == {"usageItems": []}
        assert len(transport.requests) == 1
        request = transport.requests[0]
        assert request.method == "GET"
        assert str(request.url) == (
            f"https://api.github.com/users/Octo-Cat/settings/billing/{suffix}?year=2026&month=12"
        )
        assert dict(request.url.params) == {"year": "2026", "month": "12"}
        assert request.headers["Accept"] == "application/vnd.github+json"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["X-GitHub-Api-Version"] == API_VERSION == "2026-03-10"
        assert request.extensions["timeout"] == {
            "connect": 10.0,
            "read": 30.0,
            "write": 10.0,
            "pool": 10.0,
        }
        assert delays == []
        assert transport.closed

    asyncio.run(run())


def test_decimal_precision_and_integer_types():
    async def run():
        transport = StubTransport(
            httpx.Response(
                200,
                content=b'{"amount":0.12345678901234567890123456789,"count":9007199254740993,'
                b'"nested":[{"price":1e-25}]}',
            )
        )
        async with client_for(transport, []) as client:
            report = await client.get_report("octocat", "usage", 1000, 1)
        assert report["amount"] == Decimal("0.12345678901234567890123456789")
        assert type(report["amount"]) is Decimal
        assert report["count"] == 9007199254740993
        assert type(report["count"]) is int
        assert report["nested"][0]["price"] == Decimal("1e-25")

    asyncio.run(run())


@pytest.mark.parametrize(
    "body",
    [
        b"sensitive-body",
        b"\xff",
        b"[]",
        b"null",
        b"1",
        b'"x"',
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b'{"x":-Infinity}',
        b'{"x":1e999999999999999999999}',
        b"[" * 2000,
    ],
)
def test_invalid_payload_is_sanitized(body):
    async def run():
        transport = StubTransport(httpx.Response(200, content=body))
        async with client_for(transport, []) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.INVALID_PAYLOAD)
        assert len(transport.requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, ProviderErrorCode.AUTHENTICATION),
        (403, ProviderErrorCode.PERMISSION),
        (404, ProviderErrorCode.UNSUPPORTED),
        (400, ProviderErrorCode.INVALID_PAYLOAD),
        (422, ProviderErrorCode.INVALID_PAYLOAD),
        (302, ProviderErrorCode.INVALID_PAYLOAD),
    ],
)
def test_http_errors_are_sanitized_and_not_retried(status, code):
    async def run():
        transport = StubTransport(
            httpx.Response(
                status,
                content=f"sensitive-body {TOKEN}".encode(),
                headers={"Location": f"https://evil.example/{TOKEN}", "x-ratelimit-reset": "0"},
            )
        )
        delays = []
        async with client_for(transport, delays) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, code)
        assert len(transport.requests) == 1
        assert delays == []

    asyncio.run(run())


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError(f"https://api.github.com/octocat {TOKEN}"),
        httpx.ConnectTimeout(TOKEN),
        httpx.ReadTimeout(TOKEN),
        httpx.WriteTimeout(TOKEN),
        httpx.PoolTimeout(TOKEN),
        httpx.Response(500),
        httpx.Response(503),
    ],
)
def test_transient_failures_retry_with_bounded_backoff(failure):
    async def run():
        transport = StubTransport(failure, failure, httpx.Response(200, json={}))
        delays = []
        async with client_for(transport, delays) as client:
            assert await client.get_report("octocat", "usage", 2026, 12) == {}
        assert len(transport.requests) == 3
        assert delays == [1.0, 2.0]

    asyncio.run(run())


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError(TOKEN), httpx.ReadTimeout(TOKEN), httpx.Response(500), httpx.Response(599)],
)
@pytest.mark.parametrize("max_retries", [0, 2])
def test_transient_retry_exhaustion(failure, max_retries):
    async def run():
        transport = StubTransport(*([failure] * (max_retries + 1)))
        delays = []
        async with client_for(transport, delays, max_retries=max_retries) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.SOURCE_UNAVAILABLE)
        assert len(transport.requests) == max_retries + 1
        assert len(delays) == max_retries

    asyncio.run(run())


def test_non_retryable_transport_error_is_sanitized():
    async def run():
        transport = StubTransport(httpx.RemoteProtocolError(f"sensitive-body {TOKEN}"))
        async with client_for(transport, []) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.SOURCE_UNAVAILABLE)
        assert len(transport.requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    ("status", "headers", "delay"),
    [
        (429, {"Retry-After": "3.5"}, 3.5),
        (403, {"Retry-After": "4"}, 4.0),
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(NOW.timestamp() + 5)}, 5.0),
        (429, {"Retry-After": format_datetime(NOW + timedelta(seconds=6), usegmt=True)}, 6.0),
        (429, {"Retry-After": "2", "x-ratelimit-reset": str(NOW.timestamp() + 7)}, 7.0),
        (429, {"Retry-After": "60"}, 60.0),
        (429, {}, 60.0),
        (403, {"x-ratelimit-remaining": "0"}, 60.0),
        (429, {"Retry-After": "invalid", "x-ratelimit-reset": "invalid"}, 60.0),
        (429, {"Retry-After": "NaN", "x-ratelimit-reset": "Infinity"}, 60.0),
        (429, {"Retry-After": "-1", "x-ratelimit-reset": str(NOW.timestamp() - 1)}, 1.0),
        (503, {"Retry-After": "8"}, 8.0),
    ],
)
def test_rate_limit_deadlines(status, headers, delay):
    async def run():
        transport = StubTransport(
            httpx.Response(status, headers=headers), httpx.Response(200, json={})
        )
        delays = []
        async with client_for(transport, delays) as client:
            assert await client.get_report("octocat", "usage", 2026, 12) == {}
        assert len(transport.requests) == 2
        assert delays == [delay]

    asyncio.run(run())


@pytest.mark.parametrize(
    "headers",
    [
        {"Retry-After": "60.001"},
        {"Retry-After": "1e1000"},
        {"Retry-After": format_datetime(NOW + timedelta(seconds=61), usegmt=True)},
        {"x-ratelimit-reset": str(NOW.timestamp() + 61)},
        {"Retry-After": "1", "x-ratelimit-reset": str(NOW.timestamp() + 61)},
    ],
)
@pytest.mark.parametrize("status", [429, 503])
def test_long_server_deadline_never_retries_early(headers, status):
    async def run():
        transport = StubTransport(httpx.Response(status, headers=headers))
        delays = []
        async with client_for(transport, delays) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.RATE_LIMITED)
        assert len(transport.requests) == 1
        assert delays == []

    asyncio.run(run())


@pytest.mark.parametrize("status", [403, 429])
def test_rate_limit_exhaustion(status):
    async def run():
        response = httpx.Response(status, headers={"Retry-After": "1"})
        transport = StubTransport(response, response, response)
        delays = []
        async with client_for(transport, delays) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.RATE_LIMITED)
        assert len(transport.requests) == 3
        assert delays == [1.0, 2.0]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("username", "../user"),
        ("username", "octocat/../user"),
        ("username", "%2fuser"),
        ("username", "https://evil.example"),
        ("username", "octo?cat"),
        ("username", ""),
        ("username", "-octocat"),
        ("username", "octocat-"),
        ("username", "octo--cat"),
        ("username", "a" * 40),
        ("username", None),
        ("username", "\u00e9"),
        ("report_type", "unknown"),
        ("report_type", "../usage"),
        ("report_type", []),
        ("year", 999),
        ("year", 10000),
        ("year", True),
        ("year", "2026"),
        ("month", 0),
        ("month", 13),
        ("month", True),
        ("month", 1.0),
    ],
)
def test_local_report_validation_never_sends_request(field, value):
    async def run():
        transport = StubTransport()
        args = dict(username="octocat", report_type="usage", year=2026, month=12)
        args[field] = value
        async with client_for(transport, []) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report(**args)
        assert_sanitized(error, ProviderErrorCode.CONFIGURATION)
        assert transport.requests == []

    asyncio.run(run())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"token": SecretStr("")},
        {"token": SecretStr("bad\nheader")},
        {"token": SecretStr("has space")},
        {"token": "not-secret"},
        {"max_retries": -1},
        {"max_retries": 11},
        {"max_retries": True},
        {"max_retries": 1.5},
        {"sleep": None},
        {"clock": None},
    ],
)
def test_constructor_rejects_invalid_configuration(kwargs):
    with pytest.raises(ProviderError) as error:
        BillingClient(**({"token": SecretStr(TOKEN)} | kwargs))
    assert_sanitized(error, ProviderErrorCode.CONFIGURATION)


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"login": "OctoCat"}, None),
        ({"login": "someone-else"}, ProviderErrorCode.CONFIGURATION),
        ({}, ProviderErrorCode.INVALID_PAYLOAD),
        ({"login": None}, ProviderErrorCode.INVALID_PAYLOAD),
        ({"login": 12}, ProviderErrorCode.INVALID_PAYLOAD),
        ({"login": ""}, ProviderErrorCode.INVALID_PAYLOAD),
    ],
)
def test_explicit_identity_validation(payload, code):
    async def run():
        transport = StubTransport(httpx.Response(200, json=payload))
        async with client_for(transport, []) as client:
            if code is None:
                assert await client.validate_identity("octocat") is None
            else:
                with pytest.raises(ProviderError) as error:
                    await client.validate_identity("octocat")
                assert_sanitized(error, code)
        assert len(transport.requests) == 1
        assert str(transport.requests[0].url) == "https://api.github.com/user"

    asyncio.run(run())


def test_invalid_identity_username_never_sends_request():
    async def run():
        transport = StubTransport()
        async with client_for(transport, []) as client:
            with pytest.raises(ProviderError) as error:
                await client.validate_identity("../user")
        assert_sanitized(error, ProviderErrorCode.CONFIGURATION)
        assert transport.requests == []

    asyncio.run(run())


def test_close_is_idempotent_and_closed_client_rejects_requests():
    async def run():
        transport = StubTransport()
        client = client_for(transport, [])
        await client.aclose()
        await client.aclose()
        assert transport.closed
        with pytest.raises(ProviderError) as error:
            await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.CONFIGURATION)
        with pytest.raises(ProviderError) as error:
            async with client:
                pytest.fail("Closed client must not reopen")
        assert_sanitized(error, ProviderErrorCode.CONFIGURATION)
        assert transport.requests == []

    asyncio.run(run())


def test_context_manager_closes_on_exception():
    async def run():
        transport = StubTransport()
        with pytest.raises(RuntimeError, match="test failure"):
            async with client_for(transport, []):
                raise RuntimeError("test failure")
        assert transport.closed

    asyncio.run(run())


def test_backoff_never_exceeds_sixty_seconds():
    async def run():
        transport = StubTransport(*([httpx.Response(503)] * 8), httpx.Response(200, json={}))
        delays = []
        async with client_for(transport, delays, max_retries=8) as client:
            assert await client.get_report("octocat", "usage", 9999, 12) == {}
        assert delays == [1, 2, 4, 8, 16, 32, 60, 60]
        assert len(transport.requests) == 9

    asyncio.run(run())


def test_rate_limit_with_retries_disabled_does_not_sleep():
    async def run():
        transport = StubTransport(httpx.Response(429, headers={"Retry-After": "1"}))
        delays = []
        async with client_for(transport, delays, max_retries=0) as client:
            with pytest.raises(ProviderError) as error:
                await client.get_report("octocat", "usage", 2026, 12)
        assert_sanitized(error, ProviderErrorCode.RATE_LIMITED)
        assert delays == []
        assert len(transport.requests) == 1

    asyncio.run(run())


def test_cancellation_during_retry_propagates_and_closes():
    async def run():
        transport = StubTransport(httpx.Response(503))

        async def sleep(seconds):
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            async with BillingClient(SecretStr(TOKEN), transport=transport, sleep=sleep) as client:
                await client.get_report("octocat", "usage", 2026, 12)
        assert transport.closed
        assert len(transport.requests) == 1

    asyncio.run(run())
