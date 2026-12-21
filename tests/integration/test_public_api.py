import gzip
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config.schema import RootConfig
from app.database.models import ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.domain.observations import MetricObservation
from app.main import create_app
from app.settings import AppSettings, ProviderId

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


@pytest.fixture
def server(tmp_path, monkeypatch):
    clients = []

    def start(provider=ProviderId.PERSONAL_BILLING, migrated=True, public_config_yaml=None):
        url = f"sqlite:///{tmp_path / (provider.value + '.db')}"
        if migrated:
            migration = Config("alembic.ini")
            migration.set_main_option("sqlalchemy.url", url)
            command.upgrade(migration, "head")
        config = RootConfig(
            app={"username": "alice"},
            data_source={"provider": provider},
            stats={"history": {"period": "all"}},
        )
        config.data_source.opentelemetry.enabled = True
        config_path = tmp_path / "config.yml"
        config_path.write_text(config.model_dump_json())
        settings = AppSettings(
            _env_file=None,
            github_username="alice",
            data_provider=provider,
            github_token="github-secret",
            otel_ingest_token="otel-secret",
            cron_secret="synthetic-cron-secret",
            github_organisation="demo-org" if provider == ProviderId.ORGANISATION else None,
            database_url=url,
            config_path=config_path,
            public_config_yaml=public_config_yaml,
        )
        monkeypatch.setattr("app.main.load_settings", lambda: settings)
        client = TestClient(create_app())
        client.__enter__()
        clients.append(client)
        service = client.app.state.stats_service
        service.clock = lambda: NOW
        if migrated:
            with Session(service.engine) as session, session.begin():
                session.add(
                    ProviderState(
                        provider_id=provider,
                        checkpoint={"username": "alice", "private": "private-report-url"},
                        last_success_at=NOW,
                    )
                )
        return client, service

    yield start
    for client in reversed(clients):
        client.__exit__(None, None, None)


def write_value(service, value="12345.67890123456789", *, provider=None):
    provider = provider or service.settings.data_provider
    metric = {
        ProviderId.PERSONAL_BILLING: "tokens.input",
        ProviderId.ORGANISATION: "org.cli.tokens.input",
        ProviderId.OPENTELEMETRY: "otel.tokens.input",
    }[provider]
    times = (
        {"event_timestamp": NOW - timedelta(minutes=10)}
        if provider == ProviderId.OPENTELEMETRY
        else {
            "period_start": datetime(2026, 12, 1, tzinfo=UTC),
            "period_end": datetime(2027, 1, 1, tzinfo=UTC),
        }
        if provider == ProviderId.PERSONAL_BILLING
        else {
            "period_start": NOW.replace(hour=0) - timedelta(days=1),
            "period_end": NOW.replace(hour=0),
        }
    )
    row = MetricObservation(
        provider_id=provider,
        metric_key=metric,
        unit="tokens",
        numeric_value=Decimal(value),
        idempotency_key="fixture-record",
        observed_at=NOW,
        source_record_id="private-repository",
        **times,
    )
    with Session(service.engine) as session, session.begin():
        ObservationRepository(session, provider).upsert(row)
    return metric


@pytest.mark.parametrize("provider", list(ProviderId))
def test_public_svg_and_json_provider_isolation_exact_values_and_no_network(
    server, provider, monkeypatch
):
    client, service = server(provider)
    metric = write_value(service)
    write_value(
        service,
        "999999",
        provider=ProviderId.ORGANISATION
        if provider != ProviderId.ORGANISATION
        else ProviderId.PERSONAL_BILLING,
    )

    async def no_network(*args, **kwargs):
        raise AssertionError("Public routes must not fetch GitHub")

    monkeypatch.setattr("httpx.AsyncClient.request", no_network)
    result = client.get("/api/alice")
    assert result.status_code == 200
    payload = result.json()
    assert payload["provider_id"] == provider.value
    assert payload["metrics"] == [
        {
            "metric_key": metric,
            "label": payload["metrics"][0]["label"],
            "value": "12345.67890123456789",
            "unit": "tokens",
        }
    ]
    assert payload["selected_period"] == "all"
    assert payload["first_data_at"] is not None
    for path in ("/alice", "/alice.svg", "/ALICE"):
        svg = client.get(path)
        assert svg.status_code == 200
        assert svg.headers["content-type"].startswith("image/svg+xml")
        ElementTree.fromstring(svg.text)
        assert "12,345.67890123456789" in svg.text
        for secret in (
            "private-report-url",
            "private-repository",
            "github-secret",
            "otel-secret",
            "999999",
        ):
            assert secret not in svg.text and secret not in result.text


def test_username_and_json_disabled_routes_do_not_leak_or_query_storage(server):
    client, service = server(migrated=False)
    for path in ("/bob", "/bob.svg", "/api/bob"):
        assert client.get(path).status_code == 404
    client.app.state.public_config.api.public_json.enabled = False
    assert client.get("/api/alice").status_code == 404
    assert client.get("/alice").status_code == 503
    assert "sqlite" not in client.get("/alice").text


def test_empty_state_and_real_database_readiness(server):
    client, service = server()
    assert client.get("/ready").json()["database_ready"]
    assert "No data collected" in client.get("/alice").text
    result = client.get("/api/alice").json()
    assert result["metrics"] == [] and result["last_updated_at"] is None
    assert "no_data" in result["warnings"]
    client, _ = server(ProviderId.OPENTELEMETRY, migrated=False)
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 503
    assert "otel-secret" not in client.get("/ready").text


def test_rounded_card_does_not_round_json_statistics(server):
    client, service = server()
    write_value(service)
    service.config.card.number_format = "rounded"
    svg = client.get("/alice.svg")
    assert svg.status_code == 200 and "12,345.68" in svg.text
    assert client.get("/api/alice").json()["metrics"][0]["value"] == "12345.67890123456789"
    assert client.get("/config").json()["card"]["number_format"] == "rounded"


@pytest.mark.parametrize("provider", list(ProviderId))
def test_public_config_reports_effective_yaml_defaults_without_internal_settings(server, provider):
    client, service = server(
        provider,
        public_config_yaml=json.dumps(
            {
                "app": {"username": "yaml-user"},
                "data_source": {
                    "provider": "personal_billing",
                    "organisation": {
                        "organisation": "private-org",
                        "download_allowed_hosts": ["private.example.com"],
                    },
                    "personal_billing": {"backfill_months": 1},
                    "opentelemetry": {"enabled": True},
                },
                "card": {"theme": "midnight"},
                "api": {"public_json": {"enabled": False}},
            }
        ),
    )
    response = client.get("/config")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    payload = response.json()
    assert set(payload) == {"app", "data_source", "stats", "card", "api"}
    assert payload["app"] == {"username": "alice"}
    assert payload["data_source"]["provider"] == provider.value
    assert payload["data_source"]["personal_billing"]["backfill_months"] == 1
    assert payload["card"]["theme"] == "midnight"
    assert payload["card"]["layout"] == "default"
    assert payload["stats"]["history"]["period"] == 30
    assert payload["api"]["public_json"]["enabled"] is False
    assert set(payload["data_source"]["organisation"]) == {
        "scope",
        "sync_interval",
        "backfill_days",
        "max_days_per_sync",
    }
    for private in (
        "github-secret",
        "otel-secret",
        "synthetic-cron-secret",
        service.settings.database_url,
        "private-org",
        "private.example.com",
        "download_allowed_hosts",
        "public_config_yaml",
        "cron_secret",
    ):
        assert private not in response.text


def test_public_config_does_not_access_storage_or_collect(server, monkeypatch):
    client, service = server(migrated=False)

    def unexpected_call(*args, **kwargs):
        raise AssertionError("Configuration reads must not access storage or collect")

    monkeypatch.setattr(service, "get", unexpected_call)
    monkeypatch.setattr(service, "check_database", unexpected_call)
    monkeypatch.setattr("httpx.AsyncClient.request", unexpected_call)
    assert client.get("/config").status_code == 200


def test_security_headers_cover_success_and_error_without_blocking_svg_embedding(server):
    client, _ = server()
    for path in ("/health", "/ready", "/alice.svg", "/api/bob", "/docs", "/openapi.json"):
        response = client.get(path)
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "x-frame-options" not in response.headers
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_etags_cache_hit_ttl_config_and_cross_process_commit_invalidation(server, monkeypatch):
    client, service = server()
    write_value(service, "1")
    ticks = [0]
    service.timer = lambda: ticks[0]
    first = client.get("/alice")

    def no_render(*args, **kwargs):
        raise AssertionError("Expected cached card")

    with monkeypatch.context() as context:
        context.setattr("app.api.service.render_card", no_render)
        assert client.get("/alice").content == first.content
        response = client.get("/alice", headers={"If-None-Match": "W/" + first.headers["etag"]})
        assert response.status_code == 304 and response.content == b""
    external = create_engine(service.settings.database_url)
    with Session(external) as session, session.begin():
        row = session.scalar(select(ObservationRow))
        row.numeric_value = Decimal(2)
    external.dispose()
    second = client.get("/alice")
    assert second.headers["etag"] != first.headers["etag"]
    service.config.card.title = "New Title"
    third = client.get("/alice")
    assert "New Title" in third.text and third.headers["etag"] != second.headers["etag"]
    ticks[0] = 301
    service.clock = lambda: NOW + timedelta(seconds=301)
    assert client.get("/api/alice").json()["generated_at"] == "2026-12-20T12:05:01Z"


def test_partial_stale_sanitized_errors_and_account_guard(server):
    client, service = server()
    write_value(service)
    with Session(service.engine) as session, session.begin():
        row = session.scalar(select(ObservationRow))
        row.observed_at = NOW - timedelta(days=2)
        state = session.scalar(select(ProviderState))
        state.last_error_code = "source_unavailable"
        session.add(
            SyncRun(
                provider_id=service.settings.data_provider,
                started_at=NOW,
                completed_at=NOW,
                status="partial",
            )
        )
    result = client.get("/api/alice").json()
    assert result["partial"] and result["stale"]
    assert result["warnings"] == ["source_unavailable", "stale_data"]
    assert "PARTIAL / STALE" in client.get("/alice").text
    with Session(service.engine) as session, session.begin():
        state = session.scalar(select(ProviderState))
        state.checkpoint = {"username": "bob"}
    assert client.get("/api/alice").status_code == 503
    assert client.get("/ready").status_code == 503


@pytest.mark.parametrize("key,value", [("scope", "enterprise"), ("target", "other-org")])
def test_organisation_scope_and_target_are_not_mislabeled(server, key, value):
    client, service = server(ProviderId.ORGANISATION)
    write_value(service)
    with Session(service.engine) as session, session.begin():
        state = session.scalar(select(ProviderState))
        state.checkpoint = {"username": "alice", key: value}
    assert client.get("/alice").status_code == 503
    assert client.get("/ready").status_code == 503


@pytest.mark.parametrize(
    "path",
    [("resourceMetrics",), ("scopeMetrics",), ("metrics",), ("dataPoints",), ("attributes",)],
)
def test_malformed_empty_otlp_objects_do_not_receive_success(server, path):
    client, _ = server(ProviderId.OPENTELEMETRY)
    payload = otlp()
    targets = {
        "resourceMetrics": payload,
        "scopeMetrics": payload["resourceMetrics"][0],
        "metrics": payload["resourceMetrics"][0]["scopeMetrics"][0],
        "dataPoints": payload["resourceMetrics"][0]["scopeMetrics"][0]["metrics"][0]["sum"],
        "attributes": payload["resourceMetrics"][0]["resource"],
    }
    targets[path[0]][path[0]] = {}
    assert push(client, payload).status_code == 400


def otlp(value="100", time=NOW):
    nano = str(int(time.timestamp()) * 1_000_000_000)
    return {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.instance.id", "value": {"stringValue": "laptop"}},
                        {"key": "prompt", "value": {"stringValue": "private-prompt"}},
                    ]
                },
                "scopeMetrics": [
                    {
                        "metrics": [
                            {
                                "name": "otel.tokens.input",
                                "unit": "tokens",
                                "sum": {
                                    "aggregationTemporality": 1,
                                    "dataPoints": [
                                        {
                                            "timeUnixNano": nano,
                                            "asInt": value,
                                            "attributes": [
                                                {"key": "model", "value": {"stringValue": "GPT-5"}},
                                                {
                                                    "key": "prompt",
                                                    "value": {"stringValue": "private-prompt"},
                                                },
                                            ],
                                        }
                                    ],
                                },
                            }
                        ]
                    }
                ],
            }
        ]
    }


def push(client, payload=None, **kwargs):
    return client.post(
        "/metrics/otlp/v1/metrics",
        json=payload if payload is not None else otlp(),
        headers={"Authorization": "Bearer otel-secret"},
        **kwargs,
    )


def test_authenticated_otlp_ingestion_is_durable_deduplicated_content_free_and_invalidates_card(
    server,
):
    client, service = server(ProviderId.OPENTELEMETRY)
    before = client.get("/alice").headers["etag"]
    assert push(client).status_code == 200
    assert push(client).json() == {}
    payload = client.get("/api/alice").json()
    assert payload["metrics"][0]["value"] == "100"
    assert client.get("/alice").headers["etag"] != before
    with Session(service.engine) as session:
        rows = list(session.scalars(select(ObservationRow)))
        assert len(rows) == 1 and rows[0].device_id == "laptop"
        assert rows[0].dimensions == {"model": "GPT-5"}
        assert rows[0].numeric_value == Decimal(100)
    assert "private-prompt" not in json.dumps(payload)
    assert push(client, otlp("50", NOW - timedelta(days=1))).status_code == 200
    assert client.get("/api/alice").json()["metrics"][0]["value"] == "150"


def test_full_telemetry_fixture_via_authenticated_receiver_to_card(server):
    from pathlib import Path

    fixture = json.loads((Path(__file__).parents[1] / "fixtures/opentelemetry.json").read_text())
    client, _ = server(ProviderId.OPENTELEMETRY)
    names = {
        "model.request": ("otel.model_requests", "requests"),
        "token.input": ("otel.tokens.input", "tokens"),
        "token.output": ("otel.tokens.output", "tokens"),
        "chat.message": ("otel.chat_messages", "count"),
        "agent.session": ("otel.agent_sessions", "count"),
    }
    payload = otlp()
    metrics = []
    for event in fixture["events"]:
        name, unit = names[event["event_type"]]
        metrics.append(
            {
                "name": name,
                "unit": unit,
                "sum": {
                    "aggregationTemporality": 1,
                    "dataPoints": [
                        {
                            "timeUnixNano": str(
                                int(datetime.fromisoformat(event["time_unix_nano"]).timestamp())
                                * 10**9
                            ),
                            "asInt": str(event["body"]["value"]),
                            "attributes": [
                                {"key": key, "value": {"stringValue": value}}
                                for key, value in event["attributes"].items()
                            ],
                        }
                    ],
                },
            }
        )
    payload["resourceMetrics"][0]["scopeMetrics"][0]["metrics"] = metrics
    assert push(client, payload).status_code == 200
    result = client.get("/api/alice").json()
    values = {item["metric_key"]: item["value"] for item in result["metrics"]}
    assert values == {
        "otel.agent_sessions": "2",
        "otel.chat_messages": "6",
        "otel.model_requests": "30",
        "otel.tokens.input": "22300",
        "otel.tokens.output": "9100",
    }
    svg = client.get("/alice.svg")
    assert svg.status_code == 200 and "22,300" in svg.text and "9,100" in svg.text
    assert "Token history / daily" in svg.text and "Models / Model requests" in svg.text


@pytest.mark.parametrize("provider", [ProviderId.PERSONAL_BILLING, ProviderId.ORGANISATION])
def test_ingestion_is_unavailable_for_other_providers(server, provider):
    client, _ = server(provider)
    assert push(client).status_code == 404


def test_ingestion_authentication_disabled_mode_and_encodings(server):
    client, service = server(ProviderId.OPENTELEMETRY)
    assert client.post("/metrics/otlp/v1/metrics", json=otlp()).status_code == 401
    assert (
        client.post(
            "/metrics/otlp/v1/metrics", json=otlp(), headers={"Authorization": "Bearer wrong"}
        ).status_code
        == 401
    )
    headers = {
        "Authorization": "Bearer otel-secret",
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
    }
    assert (
        client.post(
            "/metrics/otlp/v1/metrics",
            content=gzip.compress(json.dumps(otlp()).encode()),
            headers=headers,
        ).status_code
        == 200
    )
    headers["Content-Type"] = "application/x-protobuf"
    assert client.post("/metrics/otlp/v1/metrics", content=b"x", headers=headers).status_code == 415
    service.config.data_source.opentelemetry.enabled = False
    assert push(client).status_code == 404


@pytest.mark.parametrize(
    "kind",
    [
        "negative",
        "nan",
        "bad-number",
        "future",
        "cumulative",
        "unknown",
        "wrong-unit",
        "malformed",
        "both-values",
    ],
)
def test_invalid_otlp_is_rejected_atomically(server, kind):
    client, service = server(ProviderId.OPENTELEMETRY)
    payload = otlp()
    metric = payload["resourceMetrics"][0]["scopeMetrics"][0]["metrics"][0]
    point = metric["sum"]["dataPoints"][0]
    if kind in {"negative", "nan", "bad-number"}:
        point["asInt"] = {"negative": "-1", "nan": "NaN", "bad-number": "not-a-number"}[kind]
    elif kind == "future":
        payload = otlp(time=NOW + timedelta(hours=1))
    elif kind == "cumulative":
        metric["sum"]["aggregationTemporality"] = 2
    elif kind == "unknown":
        metric["name"] = "unverified.inline_acceptance"
    elif kind == "wrong-unit":
        metric["unit"] = "requests"
    elif kind == "malformed":
        payload = {"resourceMetrics": "not-a-list"}
    else:
        point["asDouble"] = 1.0
    response = push(client, payload)
    assert response.status_code == 400
    with Session(service.engine) as session:
        assert session.scalar(select(ObservationRow)) is None


def test_ingestion_limits_empty_request_and_storage_failure(server):
    client, service = server(ProviderId.OPENTELEMETRY)
    assert push(client, {}).json() == {}
    config = service.config.data_source.opentelemetry
    config.max_payload_bytes = 1024
    headers = {"Authorization": "Bearer otel-secret", "Content-Type": "application/json"}
    assert (
        client.post("/metrics/otlp/v1/metrics", content=b" " * 1025, headers=headers).status_code
        == 413
    )
    headers["Content-Encoding"] = "gzip"
    assert (
        client.post(
            "/metrics/otlp/v1/metrics", content=gzip.compress(b" " * 2000), headers=headers
        ).status_code
        == 413
    )
    config.requests_per_minute = 1
    assert push(client).status_code == 429
    client, _ = server(ProviderId.PERSONAL_BILLING, migrated=False)
    assert client.get("/api/alice").status_code == 503
