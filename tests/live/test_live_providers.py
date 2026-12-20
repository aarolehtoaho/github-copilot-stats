"""Opt-in local checks; source credentials and data never enter artifacts."""

import asyncio
import os
import time
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config.schema import (
    AppConfig,
    DataSourceConfig,
    OpenTelemetryConfig,
    OrganisationConfig,
    PersonalBillingConfig,
    RootConfig,
)
from app.main import create_app
from app.providers.base import ProviderError
from app.providers.organisation.provider import OrganisationProvider
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.settings import AppSettings, ProviderId
from scripts.live_checks import missing_live_values, read_live_environment

pytestmark = pytest.mark.live


def settings_for(provider: ProviderId) -> AppSettings:
    values = read_live_environment(Path(".env"), os.environ)
    missing = missing_live_values(provider, values)
    if missing:
        pytest.skip("Local credentials missing or placeholders: " + ", ".join(missing))
    try:
        return AppSettings.model_validate(
            {
                "_env_file": None,
                "data_provider": provider,
                "github_username": values["GITHUB_USERNAME"],
                "github_token": values["GITHUB_TOKEN"] or None,
                "github_organisation": values["GITHUB_ORGANISATION"] or None,
                "github_enterprise": values["GITHUB_ENTERPRISE"] or None,
                "otel_ingest_token": values["OTEL_INGEST_TOKEN"] or None,
            }
        )
    except ValidationError:
        pytest.fail(
            "Local provider configuration invalid; check required keys and target conflicts",
            pytrace=False,
        )


async def collect(provider):
    try:
        await provider.validate_configuration()
        result = await provider.collect()
        if result.partial:
            pytest.fail(
                "Live collection incomplete: "
                + ", ".join(warning.value for warning in result.warnings),
                pytrace=False,
            )
        for row in result.observations:
            provider.get_capabilities().validate_observation(row)
    except ProviderError as error:
        pytest.fail("Live provider check failed: " + error.code.value, pytrace=False)
    finally:
        await provider.aclose()


def test_live_personal_billing():
    settings = settings_for(ProviderId.PERSONAL_BILLING)
    provider = PersonalBillingProvider(settings, PersonalBillingConfig(backfill_months=1))
    asyncio.run(collect(provider))


def test_live_managed_reports():
    settings = settings_for(ProviderId.ORGANISATION)
    config = OrganisationConfig(
        scope="enterprise" if settings.github_enterprise else "organisation",
        backfill_days=1,
        max_days_per_sync=1,
    )
    asyncio.run(collect(OrganisationProvider(settings, config)))


def test_local_otel_key_and_receiver(tmp_path, monkeypatch):
    settings = settings_for(ProviderId.OPENTELEMETRY)
    # Exercise the real receiver in isolation, never write synthetic events to the deployment.
    settings.database_url = f"sqlite:///{tmp_path / 'otel.db'}"
    config = RootConfig(
        app=AppConfig(username=settings.username),
        data_source=DataSourceConfig(
            provider=ProviderId.OPENTELEMETRY, opentelemetry=OpenTelemetryConfig(enabled=True)
        ),
    )
    settings.config_path = tmp_path / "config.yml"
    settings.config_path.write_text(config.model_dump_json())
    migration = Config("alembic.ini")
    migration.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(migration, "head")
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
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
                                            "timeUnixNano": str(time.time_ns()),
                                            "asInt": "123",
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
    assert settings.otel_ingest_token is not None
    with TestClient(create_app()) as client:
        route = "/metrics/otlp/v1/metrics"
        assert client.post(route, json=payload).status_code == 401
        response = client.post(
            route,
            json=payload,
            headers={
                "Authorization": "Bearer " + settings.otel_ingest_token.get_secret_value(),
            },
        )
        assert response.status_code == 200
        assert client.get(f"/api/{settings.username}").json()["metrics"][0]["value"] == "123"
