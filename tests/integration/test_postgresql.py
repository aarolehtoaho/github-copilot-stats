"""Synthetic hosted-mode tests against an explicitly supplied isolated local database."""

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.sync import COLLECTION_LOCK
from app.database.engine import create_database_engine, database_url
from app.database.repository import ObservationRepository
from app.domain.observations import MetricObservation
from app.main import create_app
from app.settings import AppSettings, ProviderId
from scripts.generate_demo_cards import collect_case, encode_fixture_json


@pytest.fixture
def postgres():
    value = os.getenv("TEST_POSTGRES_URL")
    if not value:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated local PostgreSQL instance")
    url = database_url(value)
    if url.host not in {"localhost", "127.0.0.1"}:
        pytest.fail("PostgreSQL tests require an isolated local instance, not a hosted database")
    schema = "copilot_test_" + uuid4().hex
    admin = create_database_engine(value)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped = url.update_query_dict({"options": f"-csearch_path={schema}"})
    scoped_value = scoped.render_as_string(hide_password=False)
    engine = create_database_engine(scoped_value)
    try:
        migration = Config("alembic.ini")
        migration.set_main_option("sqlalchemy.url", scoped_value.replace("%", "%%"))
        command.upgrade(migration, "head")
        yield scoped_value, engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def hosted_settings(postgres, tmp_path, provider=ProviderId.OPENTELEMETRY):
    return AppSettings.model_validate(
        {
            "_env_file": None,
            "vercel": True,
            "github_username": "alice",
            "data_provider": provider,
            "github_token": "synthetic-github-token",
            "otel_ingest_token": "synthetic-ingest-token",
            "cron_secret": "synthetic-cron-secret",
            "database_url": postgres[0],
            "config_path": tmp_path / "unused.yml",
            "public_config_yaml": json.dumps(
                {
                    "app": {"username": "alice"},
                    "data_source": {
                        "provider": provider.value,
                        "opentelemetry": {"enabled": True},
                    },
                    "stats": {"history": {"period": "all"}},
                }
            ),
        }
    )


def test_pg_ingestion_precision_deduplication_external_commits_and_restart(
    postgres, tmp_path, monkeypatch
):
    settings = hosted_settings(postgres, tmp_path)
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    stamp = time.time_ns()
    payload = {
        "resourceMetrics": [
            {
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
                                            "timeUnixNano": str(stamp),
                                            "asDouble": "123.45678901234567890",
                                        }
                                    ],
                                },
                            }
                        ]
                    }
                ]
            }
        ]
    }
    with TestClient(create_app()) as client:
        assert client.get("/ready").status_code == 200
        for _ in range(2):
            assert (
                client.post(
                    "/metrics/otlp/v1/metrics",
                    json=payload,
                    headers={
                        "Authorization": "Bearer synthetic-ingest-token",
                    },
                ).status_code
                == 200
            )
        assert client.get("/api/alice").json()["metrics"][0]["value"] == "123.45678901234567890"
        with Session(postgres[1]) as session, session.begin():
            ObservationRepository(session, ProviderId.OPENTELEMETRY).upsert(
                MetricObservation(
                    provider_id=ProviderId.OPENTELEMETRY,
                    metric_key="otel.tokens.input",
                    unit="tokens",
                    numeric_value=Decimal(7),
                    event_timestamp=datetime.now(UTC),
                    observed_at=datetime.now(UTC),
                    idempotency_key="external-write",
                )
            )
        assert client.get("/api/alice").json()["metrics"][0]["value"] == "130.45678901234567890"
        assert client.get("/alice.svg").status_code == 200
    with TestClient(create_app()) as restarted:
        assert restarted.get("/api/alice").json()["metrics"][0]["value"] == "130.45678901234567890"


def test_pg_billing_real_fixture_pipeline(postgres):
    fixture = json.loads(
        Path("tests/fixtures/personal_billing.json").read_text(), parse_float=Decimal
    )
    stats, _, partial = asyncio.run(collect_case(fixture, "normal", database_url=postgres[0]))
    assert not partial
    assert (
        next(total.value for total in stats.totals if total.metric_key == "tokens.input") == 29100
    )


def test_pg_organisation_real_report_pipeline(postgres):
    from datetime import timedelta

    from app.config.schema import OrganisationConfig
    from app.domain.aggregation import aggregate_observations
    from app.providers.organisation.client import OrganisationClient
    from app.providers.organisation.provider import OrganisationProvider
    from app.providers.organisation.sync import OrganisationSynchronizer

    fixture = json.loads(Path("tests/fixtures/organisation.json").read_text(), parse_float=Decimal)
    now = datetime.fromisoformat(fixture["collected_at"])

    def api(request):
        day = request.url.params.get("day")
        metadata = (
            {"report_day": day}
            if day
            else {
                "report_start_day": (now.date() - timedelta(days=28)).isoformat(),
                "report_end_day": (now.date() - timedelta(days=1)).isoformat(),
            }
        )
        return httpx.Response(
            200,
            json={
                **metadata,
                "download_links": [
                    f"https://reports.example.test/{day or 'all'}.ndjson",
                ],
            },
        )

    def download(request):
        day = request.url.path.removeprefix("/").removesuffix(".ndjson")
        records = [row for row in fixture["records"] if day == "all" or row["day"] == day]
        content = "\n".join(encode_fixture_json(row) for row in records).encode()
        return httpx.Response(200, content=content)

    settings = AppSettings.model_validate(
        {
            "_env_file": None,
            "data_provider": "organisation",
            "github_username": fixture["username"],
            "github_token": "synthetic-token",
            "github_organisation": fixture["target"],
            "database_url": postgres[0],
        }
    )
    config = OrganisationConfig(
        backfill_days=28, max_days_per_sync=1, download_allowed_hosts=("reports.example.test",)
    )
    from pydantic import SecretStr

    client = OrganisationClient(
        SecretStr("synthetic-token"),
        download_allowed_hosts=config.download_allowed_hosts,
        transport=httpx.MockTransport(api),
        download_transport=httpx.MockTransport(download),
        max_retries=0,
    )
    provider = OrganisationProvider(settings, config, client=client, clock=lambda: now)

    async def run():
        try:
            result = await OrganisationSynchronizer(postgres[1], provider).run(force=True)
            assert result is not None and not result.partial
        finally:
            await provider.aclose()

    asyncio.run(run())
    with Session(postgres[1]) as session:
        stats = aggregate_observations(
            ObservationRepository(session, ProviderId.ORGANISATION).list_observations(),
            provider.get_capabilities(),
        )
    assert (
        next(
            row.value for row in stats.totals if row.metric_key == "org.user_initiated_interactions"
        )
        == 70
    )


@pytest.mark.parametrize("status, expected", [(0, 200), (1, 503), (2, 502)])
def test_pg_authenticated_cron_status_and_overlap(
    postgres, tmp_path, monkeypatch, status, expected
):
    settings = hosted_settings(postgres, tmp_path, ProviderId.PERSONAL_BILLING)
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    calls = []

    async def collect(*, force):
        calls.append(force)
        return status

    monkeypatch.setattr("app.api.sync.sync", collect)
    with TestClient(create_app()) as client:
        path = "/api/internal/sync"
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
        headers = {"Authorization": "Bearer synthetic-cron-secret"}
        with postgres[1].begin() as connection:
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": COLLECTION_LOCK})
            assert client.get(path, headers=headers).status_code == 409
            assert not calls
        assert client.get(path, headers=headers).status_code == expected
        assert calls == [False]


def test_pg_vercel_build_migration_is_idempotent(postgres, tmp_path, monkeypatch):
    from scripts.prepare_vercel import main

    settings = hosted_settings(postgres, tmp_path)
    monkeypatch.setattr("scripts.prepare_vercel.load_settings", lambda: settings)
    assert main() == main() == 0


def test_pg_cron_timeout_releases_collection_lock(postgres, tmp_path, monkeypatch):
    settings = hosted_settings(postgres, tmp_path, ProviderId.PERSONAL_BILLING)
    monkeypatch.setattr("app.main.load_settings", lambda: settings)

    async def timed_out(*, force):
        raise TimeoutError

    monkeypatch.setattr("app.api.sync.sync", timed_out)
    with TestClient(create_app()) as client:
        response = client.get(
            "/api/internal/sync", headers={"Authorization": "Bearer synthetic-cron-secret"}
        )
        assert response.status_code == 503
        assert response.json() == {"detail": "Scheduled collection unavailable"}
        with postgres[1].begin() as connection:
            assert connection.execute(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": COLLECTION_LOCK}
            ).scalar_one()


def test_pg_otel_cron_authenticates_without_polling(postgres, tmp_path, monkeypatch):
    settings = hosted_settings(postgres, tmp_path)
    monkeypatch.setattr("app.main.load_settings", lambda: settings)

    async def unexpected_collection(*, force):
        pytest.fail("OTel cron must not poll a provider")

    monkeypatch.setattr("app.api.sync.sync", unexpected_collection)
    with TestClient(create_app()) as client:
        assert client.get("/api/internal/sync").status_code == 401
        response = client.get(
            "/api/internal/sync", headers={"Authorization": "Bearer synthetic-cron-secret"}
        )
        assert response.status_code == 200
        assert response.json() == {"status": "event_driven"}
