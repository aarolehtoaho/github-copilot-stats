from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.domain.observations import MetricObservation
from app.providers.base import CollectionResult
from app.settings import ProviderId

NOW = datetime(2026, 12, 19, tzinfo=UTC)


def observation(**overrides) -> MetricObservation:
    return MetricObservation.model_validate(
        {
            "idempotency_key": "billing:2026-12:model",
            "provider_id": ProviderId.PERSONAL_BILLING,
            "metric_key": "tokens.input",
            "unit": "tokens",
            "period_start": NOW,
            "period_end": NOW + timedelta(days=1),
            "observed_at": NOW,
            **overrides,
        }
    )


def test_missing_and_zero_remain_distinct() -> None:
    missing = observation()
    zero = observation(numeric_value=0)
    assert missing.numeric_value is None
    assert zero.numeric_value == Decimal(0)
    assert missing.model_dump(mode="json")["numeric_value"] is None
    assert zero.model_dump(mode="json")["numeric_value"] == "0"
    assert missing.provider_id == ProviderId.PERSONAL_BILLING


def test_decimal_precision_and_model_name_are_preserved() -> None:
    value = "12345678901234567890.12345678901234567890"
    row = observation(numeric_value=value, dimensions={"model": "Auto / Fusion"})
    assert row.numeric_value == Decimal(value)
    assert row.model_dump(mode="json")["numeric_value"] == value
    assert row.dimensions["model"] == "Auto / Fusion"


@pytest.mark.parametrize("value", [0.1, float("inf"), "NaN", "Infinity"])
def test_invalid_numeric_values_are_rejected(value) -> None:
    with pytest.raises(ValidationError):
        observation(numeric_value=value)


def test_timestamps_are_normalized_to_utc() -> None:
    local = NOW.astimezone(timezone(timedelta(hours=2)))
    assert observation(observed_at=local).observed_at == NOW
    assert observation(observed_at=local.isoformat()).observed_at.tzinfo == UTC
    with pytest.raises(ValidationError, match="timezone"):
        observation(observed_at=NOW.replace(tzinfo=None))


@pytest.mark.parametrize(
    "overrides",
    [
        {"period_start": None},
        {"period_end": NOW},
        {"event_timestamp": NOW},
        {"period_start": None, "period_end": None},
        {"numeric_value": 0, "structured_value": {"model": "Auto"}},
        {"device_id": "device-1"},
        {"metadata": {"signed_url": "https://private.example/report?secret=token"}},
        {"dimensions": {"prompt": "private content"}},
        {"structured_value": {"response_content": "private content"}},
        {"raw_payload": {}},
    ],
)
def test_invalid_envelopes_are_rejected(overrides) -> None:
    with pytest.raises(ValidationError):
        observation(**overrides)


def test_telemetry_event_with_device_is_valid() -> None:
    row = observation(
        provider_id=ProviderId.OPENTELEMETRY,
        metric_key="otel.model_requests",
        unit="requests",
        period_start=None,
        period_end=None,
        event_timestamp=NOW,
        device_id="device-1",
    )
    assert row.device_id == "device-1"
    assert row.event_timestamp == NOW


def test_collection_rejects_mixed_providers_and_reversed_times() -> None:
    data = {
        "provider_id": ProviderId.ORGANISATION,
        "collection_started_at": NOW,
        "collection_completed_at": NOW,
        "observations": [observation()],
    }
    with pytest.raises(ValidationError, match="mix providers"):
        CollectionResult.model_validate(data)
    data.update(observations=[], collection_completed_at=NOW - timedelta(seconds=1))
    with pytest.raises(ValidationError, match="precedes"):
        CollectionResult.model_validate(data)


def test_empty_collection_does_not_manufacture_zero_metrics() -> None:
    result = CollectionResult(
        provider_id=ProviderId.PERSONAL_BILLING,
        collection_started_at=NOW,
        collection_completed_at=NOW,
    )
    assert result.observations == []
