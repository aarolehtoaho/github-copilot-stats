import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import SecretStr

from app.domain.metrics import METRIC_REGISTRY
from app.providers.base import Provider, ProviderError, ProviderErrorCode
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.providers.opentelemetry.client import OpenTelemetryClient
from app.providers.opentelemetry.normalization import normalize_event
from app.providers.opentelemetry.provider import OpenTelemetryProvider
from app.settings import AppSettings, ProviderId

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)


def settings(**values):
    return AppSettings(
        _env_file=None,
        github_username="octocat",
        data_provider=ProviderId.OPENTELEMETRY,
        otel_ingest_token="ingest-secret-token",
        **values,
    )


def test_otel_requires_opentelemetry_provider_and_token():
    with pytest.raises(ProviderError, match="configuration_error"):
        OpenTelemetryProvider(
            AppSettings(
                _env_file=None,
                github_username="octocat",
                data_provider=ProviderId.PERSONAL_BILLING,
                github_token="test-token",
            ),
        )

    with pytest.raises(Exception) as error:
        AppSettings(
            _env_file=None,
            github_username="octocat",
            data_provider=ProviderId.OPENTELEMETRY,
            otel_ingest_token=None,
        )
    assert "OTEL_INGEST_TOKEN is required" in str(error.value)


def test_client_validates_ingest_token():
    client = OpenTelemetryClient(SecretStr("secret-token"))
    client.validate_ingest_token("secret-token")
    with pytest.raises(ProviderError) as error:
        client.validate_ingest_token("wrong-token")
    assert error.value.code == ProviderErrorCode.AUTHENTICATION
    with pytest.raises(ProviderError) as error:
        client.validate_ingest_token(None)
    assert error.value.code == ProviderErrorCode.AUTHENTICATION


def test_capabilities_event_driven_no_backfill():
    provider = OpenTelemetryProvider(settings(), clock=lambda: NOW)
    caps = provider.get_capabilities()
    assert caps.provider_id == ProviderId.OPENTELEMETRY
    assert caps.collection_mode == CollectionMode.EVENT_DRIVEN
    assert caps.time_granularities == frozenset({TimeGranularity.EVENT})
    assert caps.historical_backfill is False
    assert "otel.model_requests" in caps.supported_metrics
    assert "otel.tokens.input" in caps.supported_metrics
    assert "otel.tokens.output" in caps.supported_metrics
    assert caps.supported_dimensions <= {"model", "ide", "client", "agent", "source_scope"}

    declared = ProviderCapabilities(
        provider_id=ProviderId.OPENTELEMETRY,
        display_name="Test",
        time_granularities=frozenset({TimeGranularity.EVENT}),
        historical_backfill=True,
        collection_mode=CollectionMode.EVENT_DRIVEN,
    )
    with pytest.raises(ValueError, match="backfill"):
        declared.validate_metrics()


def test_ingest_collect_drains_buffer():
    provider = OpenTelemetryProvider(settings(), clock=lambda: NOW)
    asyncio.run(provider.validate_configuration())
    provider.ingest(
        {
            "event_type": "model.request",
            "time_unix_nano": "2026-12-19T12:00:00+00:00",
            "attributes": {"model": "gpt-4", "ide": "vscode"},
            "body": {"value": 5},
        }
    )
    provider.ingest(
        {
            "event_type": "token.input",
            "time_unix_nano": 1737259200,
            "attributes": {"model": "gpt-4"},
            "body": {"value": 100},
        }
    )
    result = asyncio.run(provider.collect())
    assert result.provider_id == ProviderId.OPENTELEMETRY
    assert len(result.observations) == 2
    assert not result.partial
    assert result.warnings == []
    assert provider._buffer == []

    keys = {row.metric_key for row in result.observations}
    assert keys == {"otel.model_requests", "otel.tokens.input"}
    req = next(r for r in result.observations if r.metric_key == "otel.model_requests")
    assert req.numeric_value == Decimal(5)
    assert req.unit == "requests"
    assert req.dimensions == {"model": "gpt-4", "ide": "vscode"}
    assert req.event_timestamp is not None
    assert req.period_start is None and req.period_end is None
    tok = next(r for r in result.observations if r.metric_key == "otel.tokens.input")
    assert tok.numeric_value == Decimal(100)
    assert tok.unit == "tokens"


def test_collect_before_validation_raises():
    provider = OpenTelemetryProvider(settings(), clock=lambda: NOW)
    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.collect())
    assert error.value.code == ProviderErrorCode.CONFIGURATION


def test_invalid_event_types_are_rejected():
    for event_type in (None, [], {}):
        with pytest.raises(ProviderError) as invalid:
            normalize_event({"event_type": event_type}, observed_at=NOW)
        assert invalid.value.code == ProviderErrorCode.INVALID_PAYLOAD

    with pytest.raises(ProviderError) as error:
        normalize_event(
            {"event_type": "unknown.event", "time_unix_nano": "2026-12-19T12:00:00+00:00"},
            observed_at=NOW,
        )
    assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD

    with pytest.raises(ProviderError) as error:
        normalize_event(
            {"event_type": "model.request", "time_unix_nano": "not-a-timestamp"},
            observed_at=NOW,
        )
    assert error.value.code == ProviderErrorCode.INVALID_PAYLOAD


def test_event_value_defaults_to_one():
    rows = normalize_event(
        {"event_type": "chat.message", "time_unix_nano": "2026-12-19T12:00:00+00:00"},
        observed_at=NOW,
    )
    assert len(rows) == 1
    assert rows[0].numeric_value == Decimal(1)
    assert rows[0].unit == "count"


def test_negative_or_nonfinite_values_are_rejected():
    for value in [-1, Decimal("NaN"), Decimal("Infinity")]:
        with pytest.raises(ProviderError):
            normalize_event(
                {
                    "event_type": "model.request",
                    "time_unix_nano": "2026-12-19T12:00:00+00:00",
                    "body": {"value": value},
                },
                observed_at=NOW,
            )


def test_unsupported_dimensions_are_dropped():
    rows = normalize_event(
        {
            "event_type": "model.request",
            "time_unix_nano": "2026-12-19T12:00:00+00:00",
            "attributes": {"model": "gpt-4", "prompt": "private", "raw_payload": {}},
        },
        observed_at=NOW,
    )
    assert rows[0].dimensions == {"model": "gpt-4"}


def test_provider_implements_protocol():
    provider = OpenTelemetryProvider(settings(), clock=lambda: NOW)
    assert isinstance(provider, Provider)
    asyncio.run(provider.validate_configuration())
    caps = provider.get_capabilities()
    caps.validate_metrics()
    health = provider.get_health()
    assert health.provider_id == ProviderId.OPENTELEMETRY
    assert health.initialized


def test_otel_metrics_registered_for_otel_only():
    assert METRIC_REGISTRY.get("otel.model_requests", ProviderId.OPENTELEMETRY).unit == "requests"
    assert METRIC_REGISTRY.get("otel.tokens.input", ProviderId.OPENTELEMETRY).unit == "tokens"
    with pytest.raises(ValueError):
        METRIC_REGISTRY.get("otel.model_requests", ProviderId.PERSONAL_BILLING)
    with pytest.raises(ValueError):
        METRIC_REGISTRY.get("otel.model_requests", ProviderId.ORGANISATION)
