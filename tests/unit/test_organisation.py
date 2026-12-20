"""Synthetic examples based on the verified 2026-03-10 user report schema."""

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from app.config.schema import OrganisationConfig
from app.providers.base import Provider, ProviderError, ProviderErrorCode
from app.providers.organisation import OrganisationClient, OrganisationProvider, normalize_records
from app.providers.organisation import client as client_module
from app.providers.organisation.normalization import FIELDS
from app.providers.organisation.provider import retention_start
from app.settings import AppSettings, ProviderId

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)
DAY = date(2026, 12, 18)
LINK = "https://reports.example.test/shard?signature=private-secret"


def settings(**values):
    return AppSettings(
        _env_file=None,
        github_username="octocat",
        data_provider=ProviderId.ORGANISATION,
        github_token="admin-token",
        **({"GITHUB_ORGANISATION": "example-org"} | values),
    )


def normalize(records, **values):
    return normalize_records(
        records,
        **(
            dict(
                username="octocat",
                scope="organisation",
                target="example-org",
                start_day=DAY,
                end_day=DAY,
                observed_at=NOW,
            )
            | values
        ),
    )


def record(**values):
    return {"user_login": "OCTOCAT", "day": DAY.isoformat(), **values}


def run_client(api, download, *, day=DAY, scope="organisation", hosts=("reports.example.test",)):
    async def run():
        instance = OrganisationClient(
            SecretStr("admin-token"),
            download_allowed_hosts=hosts,
            transport=httpx.MockTransport(api),
            download_transport=httpx.MockTransport(download),
            max_retries=0,
        )
        try:
            return await instance.get_report(scope, "example-org", day)
        finally:
            await instance.aclose()

    return asyncio.run(run())


def metadata(request):
    return httpx.Response(200, json={"report_day": DAY.isoformat(), "download_links": [LINK]})


def test_both_scope_paths_api_headers_and_unauthenticated_download():
    calls = []
    for scope, prefix in (("organisation", "orgs"), ("enterprise", "enterprises")):

        def api(request, prefix=prefix):
            assert request.url.path == f"/{prefix}/example-org/copilot/metrics/reports/users-1-day"
            assert dict(request.url.params) == {"day": DAY.isoformat()}
            assert request.headers["authorization"] == "Bearer admin-token"
            assert request.headers["x-github-api-version"] == "2026-03-10"
            calls.append(request)
            return metadata(request)

        def download(request):
            assert "authorization" not in request.headers
            assert "x-github-api-version" not in request.headers
            assert request.url.host == "reports.example.test"
            return httpx.Response(200, content=b'{"user_login":"octocat","day":"2026-12-18"}\n')

        result = run_client(api, download, scope=scope)
        assert result["report_start_day"] == result["report_end_day"] == DAY
    assert len(calls) == 2


def test_latest_metadata_and_decimal_ndjson_shards():
    def api(request):
        assert request.url.path.endswith("/users-28-day/latest")
        assert not request.url.params
        return httpx.Response(
            200,
            json={
                "report_start_day": "2026-11-21",
                "report_end_day": DAY.isoformat(),
                "download_links": [LINK, LINK.replace("shard", "second")],
            },
        )

    result = run_client(
        api,
        lambda _: httpx.Response(
            200, content=b'{"ai_credits_used":0.12345678901234567890123456789}\n'
        ),
        day=None,
    )
    assert len(result["records"]) == 2
    assert result["records"][0]["ai_credits_used"] == Decimal("0.12345678901234567890123456789")


def test_download_url_security_and_empty_allowlist_fail_closed():
    links = [
        "http://reports.example.test/x",
        "https://u:p@reports.example.test/x",
        "https://reports.example.test/x#fragment",
        "https://reports.example.test:444/x",
        "https://localhost/x",
        "https://127.0.0.1/x",
        "https://127.1/x",
        "https://2130706433/x",
        "https://0x7f000001/x",
        "https://169.254.169.254/x",
        "https://[::1]/x",
        "https://unlisted.example.test/x",
        "https://reports.example.test./x",
    ]
    for link in links + [LINK]:

        def api(_, link=link):
            return httpx.Response(
                200, json={"report_day": DAY.isoformat(), "download_links": [link]}
            )

        def forbidden(_):
            pytest.fail("Unsafe URL reached download transport")

        with pytest.raises(ProviderError) as error:
            run_client(
                api,
                forbidden,
                hosts=()
                if link == LINK
                else (
                    "reports.example.test",
                    "localhost",
                    "127.0.0.1",
                    "127.1",
                    "2130706433",
                    "0x7f000001",
                    "169.254.169.254",
                ),
            )
        assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD
        assert "private-secret" not in str(error.value)


def test_download_redirect_is_never_followed():
    calls = []

    def download(request):
        calls.append(request)
        return httpx.Response(302, headers={"location": "https://other.test/private"})

    with pytest.raises(ProviderError) as error:
        run_client(metadata, download)
    assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD and len(calls) == 1


def test_httpx_logs_do_not_expose_signed_download_urls(caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    run_client(metadata, lambda _: httpx.Response(200, content=b"{}\n"))
    assert "private-secret" not in caplog.text
    assert "signature" not in caplog.text and "/shard" not in caplog.text


def test_metadata_required_dates_links_and_link_limit():
    payloads = [
        {},
        {"report_day": DAY.isoformat()},
        {"report_day": "2026-12-17", "download_links": []},
        {"report_day": DAY.isoformat(), "download_links": "not-list"},
        {"report_day": DAY.isoformat(), "download_links": [LINK] * 33},
        {"report_day": DAY.isoformat(), "download_links": [LINK, LINK]},
    ]
    for payload in payloads:
        with pytest.raises(ProviderError) as error:
            run_client(
                lambda _, payload=payload: httpx.Response(200, json=payload),
                lambda _: pytest.fail(),
            )
        assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD


def test_empty_links_are_verified_empty_without_download_hosts():
    result = run_client(
        lambda _: httpx.Response(
            200,
            json={
                "report_day": DAY.isoformat(),
                "download_links": [],
            },
        ),
        lambda _: pytest.fail(),
        hosts=(),
    )
    assert result["records"] == []


def test_ndjson_rejects_malformed_bytes_numbers_lines_and_nonobjects():
    for body in [
        b"{}\n\n",
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b"[]",
        b"\xff",
        b'{"x":1,"x":2}',
        b'{"x":',
        b"{}\nnot-json",
    ]:
        with pytest.raises(ProviderError) as error:
            run_client(metadata, lambda _, body=body: httpx.Response(200, content=body))
        assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD


def test_streamed_aggregate_and_line_limits(monkeypatch):
    monkeypatch.setattr(client_module, "MAX_REPORT_BYTES", 8)

    def api(_):
        return httpx.Response(
            200,
            json={
                "report_day": DAY.isoformat(),
                "download_links": [
                    LINK,
                    LINK.replace("shard", "second"),
                ],
            },
        )

    with pytest.raises(ProviderError):
        run_client(api, lambda _: httpx.Response(200, content=b'{"x":1}\n'))
    monkeypatch.setattr(client_module, "MAX_REPORT_BYTES", 1024)
    monkeypatch.setattr(client_module, "MAX_LINE_BYTES", 5)
    with pytest.raises(ProviderError):
        run_client(metadata, lambda _: httpx.Response(200, content=b'{"x":1}\n'))


def test_truncated_download_stream_is_sanitized():
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"user_login":"octocat"}\n'
            raise httpx.RemoteProtocolError("signed private-secret")

    with pytest.raises(ProviderError) as error:
        run_client(metadata, lambda _: httpx.Response(200, stream=Broken()))
    assert str(error.value) == "source_unavailable"
    with pytest.raises(ProviderError) as error:
        run_client(
            metadata,
            lambda _: httpx.Response(200, content=b"{}\n", headers={"content-length": "999"}),
        )
    assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD


def test_expired_download_refreshes_metadata_only_once():
    calls = []

    def api(request):
        calls.append(request)
        return metadata(request)

    with pytest.raises(ProviderError) as error:
        run_client(api, lambda _: httpx.Response(403))
    assert len(calls) == 2 and str(error.value) == "source_unavailable"


def test_api_roles_are_sanitized_without_identity_endpoint():
    for status, code in (
        (401, ProviderErrorCode.AUTHENTICATION),
        (403, ProviderErrorCode.PERMISSION),
        (404, ProviderErrorCode.UNSUPPORTED),
    ):

        def api(request, status=status):
            assert request.url.path != "/user"
            return httpx.Response(status, json={"message": "private details"})

        with pytest.raises(ProviderError) as error:
            run_client(api, lambda _: pytest.fail())
        assert error.value.code == code and str(error.value) == code.value


def test_bounded_transient_download_retry_and_expiry_recovery():
    async def run():
        calls = []

        def download(request):
            calls.append(request)
            return httpx.Response(503 if len(calls) == 1 else 200, content=b"{}\n")

        instance = OrganisationClient(
            SecretStr("admin-token"),
            download_allowed_hosts=("reports.example.test",),
            transport=httpx.MockTransport(metadata),
            download_transport=httpx.MockTransport(download),
            max_retries=1,
        )

        async def no_sleep(_):
            pass

        instance._api._sleep = no_sleep
        try:
            assert (await instance.get_report("organisation", "example-org", DAY))["records"] == [
                {}
            ]
            assert len(calls) == 2
        finally:
            await instance.aclose()

    asyncio.run(run())


def test_all_verified_metrics_precision_zero_missing_and_private_fields():
    raw = record(ai_credits_used=Decimal("0.12345678901234567890123456789"))
    for path, _, unit in FIELDS:
        if unit == "credits":
            continue
        current = raw
        parts = path.split(".")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = 0 if "deleted" in path else 9007199254740993
    raw.update(user_id=123, repository="private-repository", prompt="private-prompt", avg=999)
    rows = normalize([raw])
    assert len(rows) == len(FIELDS) == 17
    assert rows[0].numeric_value == raw["ai_credits_used"]
    assert {row.metric_key: row.numeric_value for row in rows}["org.loc.deleted"] == 0
    assert all(row.period_end - row.period_start == timedelta(days=1) for row in rows)
    assert all(row.source_record_id is None and row.device_id is None for row in rows)
    assert "private" not in str(rows) and "user_id" not in str(rows)
    assert normalize([record(ai_credits_used=None)]) == []


def test_other_user_filter_precedes_full_validation():
    rows = normalize(
        [
            {
                "user_login": "someone-else",
                "day": "garbage",
                "ai_credits_used": -100,
                "totals_by_cli": ["malformed"],
                "prompt": "private",
            },
            record(code_generation_activity_count=3),
        ]
    )
    assert len(rows) == 1 and rows[0].numeric_value == 3


def test_strict_counts_and_finite_nonnegative_credits():
    for value in [True, -1, 1.0, Decimal("1"), "1"]:
        with pytest.raises(ProviderError):
            normalize([record(code_generation_activity_count=value)])
    for value in [True, -1, 0.1, "1.2", Decimal("NaN"), Decimal("Infinity")]:
        with pytest.raises(ProviderError):
            normalize([record(ai_credits_used=value)])
    assert normalize([record(ai_credits_used=0)])[0].numeric_value == 0


def test_row_day_nested_shapes_and_duplicates():
    for raw in [
        record(day="2026-12-17"),
        record(day="20261218"),
        record(totals_by_cli=[]),
        {"day": DAY.isoformat()},
    ]:
        with pytest.raises(ProviderError) as error:
            normalize([raw])
        assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD
    raw = record(code_generation_activity_count=2)
    assert len(normalize([raw, raw.copy()])) == 1
    with pytest.raises(ProviderError):
        normalize([raw, record(code_generation_activity_count=3)])


def test_daily_rolling_identity_and_scope_separation():
    raw = record(ai_credits_used=1, code_generation_activity_count=2)
    daily = normalize([raw])
    rolling = normalize([raw], start_day=DAY - timedelta(days=27))
    assert {row.idempotency_key for row in daily} == {row.idempotency_key for row in rolling}
    assert len({row.idempotency_key for row in daily}) == 1
    assert daily[0].idempotency_key != normalize([raw], scope="enterprise")[0].idempotency_key
    assert daily[0].idempotency_key != normalize([raw], target="other")[0].idempotency_key


def test_retention_official_start_year_and_leap_day():
    assert retention_start(date(2025, 10, 20)) == date(2025, 10, 10)
    assert retention_start(NOW.date()) == date(2025, 12, 19)
    assert retention_start(date(2028, 2, 29)) == date(2027, 2, 28)


def test_environment_scope_precedence_and_explicit_yaml_conflict():
    class Fake:
        async def aclose(self):
            pass

    instance = OrganisationProvider(
        settings(GITHUB_ORGANISATION=None, github_enterprise="ent"),
        OrganisationConfig(),
        client=Fake(),
        clock=lambda: NOW,
    )
    assert instance.scope == "enterprise" and instance.target == "ent"
    instance = OrganisationProvider(
        settings(), OrganisationConfig(organisation="yaml-target"), client=Fake(), clock=lambda: NOW
    )
    assert instance.target == "example-org"
    with pytest.raises(ProviderError):
        OrganisationProvider(settings(), OrganisationConfig(scope="enterprise"), client=Fake())
    with pytest.raises(ProviderError):
        OrganisationProvider(settings(), OrganisationConfig(enterprise="ent"), client=Fake())


def test_provider_protocol_capabilities_local_validation_and_safe_health():
    class Fake:
        closed = False

        async def get_report(self, scope, target, day=None):
            return {"report_start_day": DAY, "report_end_day": DAY, "records": []}

        async def aclose(self):
            self.closed = True

    fake = Fake()
    instance = OrganisationProvider(
        settings(), OrganisationConfig(backfill_days=1), client=fake, clock=lambda: NOW
    )
    assert isinstance(instance, Provider)
    instance.get_capabilities().validate_metrics()
    assert instance.get_capabilities().supported_metrics == frozenset(key for _, key, _ in FIELDS)
    with pytest.raises(ProviderError):
        asyncio.run(instance.collect())
    asyncio.run(instance.validate_configuration())
    result = asyncio.run(instance.collect())
    assert result.checkpoint == {f"day:{DAY}": NOW.isoformat()}
    assert not result.partial and "admin-token" not in instance.get_health().model_dump_json()
    assert instance.get_health().source_history_start.date() == date(2025, 12, 19)
    asyncio.run(instance.aclose())
    assert fake.closed
