import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.domain.metrics import METRIC_REGISTRY, MetricDefinition, MetricRegistry
from app.domain.observations import MetricObservation
from app.providers.base import (
    CollectionResult,
    ProviderError,
    ProviderErrorCode,
    ProviderHealth,
)
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.providers.registry import ProviderRegistry
from app.settings import AppSettings, ProviderId


def capabilities(provider_id=ProviderId.PERSONAL_BILLING, **overrides):
    return ProviderCapabilities(
        provider_id=provider_id,
        display_name="Test provider",
        supported_metrics=frozenset({"tokens.input"}),
        supported_dimensions=frozenset({"model"}),
        time_granularities=frozenset({TimeGranularity.MONTH}),
        historical_backfill=True,
        collection_mode=CollectionMode.POLLING,
        **overrides,
    )


class FakeProvider:
    def __init__(self, settings):
        self.provider_id = settings.data_provider
        self.validated = False

    async def validate_configuration(self):
        self.validated = True

    def get_capabilities(self):
        return capabilities(self.provider_id)

    async def collect(self):
        now = datetime.now(UTC)
        return CollectionResult(
            provider_id=self.provider_id,
            collection_started_at=now,
            collection_completed_at=now,
        )

    def get_health(self):
        return ProviderHealth(provider_id=self.provider_id, initialized=self.validated)

    async def aclose(self):
        pass


def settings():
    return AppSettings(
        _env_file=None,
        github_username="octocat",
        data_provider=ProviderId.PERSONAL_BILLING,
        github_token="test-token",
    )


def test_registry_initializes_only_selected_provider() -> None:
    calls = []

    def selected(config):
        calls.append(config.data_provider)
        return FakeProvider(config)

    def inactive(config):
        pytest.fail("Inactive provider must never be instantiated")

    registry = ProviderRegistry(
        {
            ProviderId.PERSONAL_BILLING: selected,
            ProviderId.ORGANISATION: inactive,
            ProviderId.OPENTELEMETRY: inactive,
        }
    )
    provider = asyncio.run(registry.initialize(settings()))
    assert provider.validated
    assert calls == [ProviderId.PERSONAL_BILLING]
    assert provider.get_health().initialized
    assert asyncio.run(provider.collect()).observations == []


def test_unimplemented_provider_is_not_faked() -> None:
    with pytest.raises(ProviderError) as error:
        asyncio.run(ProviderRegistry({}).initialize(settings()))
    assert error.value.code == ProviderErrorCode.UNSUPPORTED


def test_registry_rejects_invalid_provider_id() -> None:
    with pytest.raises(ValueError):
        ProviderRegistry({"unknown": FakeProvider})


def test_registry_rejects_mismatched_provider() -> None:
    class WrongProvider(FakeProvider):
        def get_capabilities(self):
            return capabilities(ProviderId.ORGANISATION)

    with pytest.raises(ProviderError) as error:
        asyncio.run(
            ProviderRegistry({ProviderId.PERSONAL_BILLING: WrongProvider}).initialize(settings())
        )
    assert error.value.code == ProviderErrorCode.CONFIGURATION


def test_registry_rejects_incomplete_contract() -> None:
    with pytest.raises(ProviderError) as error:
        asyncio.run(
            ProviderRegistry({ProviderId.PERSONAL_BILLING: lambda config: object()}).initialize(
                settings()
            )
        )
    assert error.value.code == ProviderErrorCode.CONFIGURATION


def test_registry_rejects_unregistered_capabilities_before_configuration() -> None:
    class InvalidProvider(FakeProvider):
        def get_capabilities(self):
            return capabilities().model_copy(update={"supported_metrics": {"invented.metric"}})

        async def validate_configuration(self):
            pytest.fail("Invalid capabilities must fail before provider initialization")

    with pytest.raises(ProviderError) as error:
        asyncio.run(
            ProviderRegistry({ProviderId.PERSONAL_BILLING: InvalidProvider}).initialize(settings())
        )
    assert error.value.code == ProviderErrorCode.CONFIGURATION


def test_event_capabilities_reject_historical_backfill() -> None:
    declared = ProviderCapabilities(
        provider_id=ProviderId.OPENTELEMETRY,
        display_name="Test telemetry",
        time_granularities=frozenset({TimeGranularity.EVENT}),
        historical_backfill=True,
        collection_mode=CollectionMode.EVENT_DRIVEN,
    )
    with pytest.raises(ValueError, match="backfill"):
        declared.validate_metrics()


def test_capabilities_reject_sensitive_dimensions() -> None:
    declared = capabilities().model_copy(update={"supported_dimensions": {"prompt"}})
    with pytest.raises(ValueError, match="dimensions"):
        declared.validate_metrics()


def test_capabilities_do_not_imply_other_metrics_are_available() -> None:
    declared = capabilities()
    declared.validate_metrics()
    assert declared.supported_metrics == {"tokens.input"}
    assert "billing.amount.net" not in declared.supported_metrics
    with pytest.raises(ValueError):
        capabilities(ProviderId.ORGANISATION).validate_metrics()


def test_capabilities_validate_provider_metric_unit_and_dimensions() -> None:
    now = datetime.now(UTC)
    row = MetricObservation(
        idempotency_key="one",
        provider_id=ProviderId.PERSONAL_BILLING,
        metric_key="tokens.input",
        unit="tokens",
        numeric_value=0,
        period_start=now,
        period_end=now + timedelta(days=1),
        observed_at=now,
        dimensions={"model": "Auto"},
    )
    declared = capabilities()
    declared.validate_observation(row)
    for changes in (
        {"provider_id": ProviderId.ORGANISATION},
        {"metric_key": "tokens.output"},
        {"unit": "requests"},
        {"dimensions": {"language": "python"}},
        {"period_start": None, "period_end": None, "event_timestamp": now},
    ):
        modified = MetricObservation.model_validate({**row.model_dump(), **changes})
        with pytest.raises(ValueError):
            declared.validate_observation(modified)


def test_registry_keeps_billing_semantics_separate() -> None:
    gross = METRIC_REGISTRY.get("billing.amount.gross", ProviderId.PERSONAL_BILLING)
    net = METRIC_REGISTRY.get("billing.amount.net", ProviderId.PERSONAL_BILLING)
    assert gross.key != net.key
    assert gross.unit is None
    assert net.format_value(Decimal("0.000001")) == "0.000001"
    assert METRIC_REGISTRY.get("tokens.input", ProviderId.PERSONAL_BILLING).unit == "tokens"
    with pytest.raises(ValueError):
        METRIC_REGISTRY.get("tokens.input", ProviderId.OPENTELEMETRY)
    with pytest.raises(ValueError):
        METRIC_REGISTRY.get("invented.metric", ProviderId.PERSONAL_BILLING)


def test_duplicate_metric_definitions_are_rejected() -> None:
    definition = METRIC_REGISTRY.get("tokens.input", ProviderId.PERSONAL_BILLING)
    with pytest.raises(ValueError, match="Duplicate"):
        MetricRegistry([definition, definition])


def test_ratio_definitions_require_explicit_semantics() -> None:
    definition = MetricDefinition(
        key="org.test_ratio",
        label="Test ratio",
        description="Test-only ratio",
        unit="percent",
        provider_ids=frozenset({ProviderId.ORGANISATION}),
        is_ratio=True,
    )
    with pytest.raises(ValueError, match="Ratio"):
        MetricRegistry([definition])
