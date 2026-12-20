from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any

from app.domain.observations import MetricObservation
from app.providers.base import ProviderError, ProviderErrorCode
from app.settings import ProviderId

_METRIC_BY_EVENT_TYPE = {
    "model.request": "otel.model_requests",
    "token.input": "otel.tokens.input",
    "token.output": "otel.tokens.output",
    "chat.message": "otel.chat_messages",
    "agent.session": "otel.agent_sessions",
}

_UNIT_BY_METRIC = {
    "otel.model_requests": "requests",
    "otel.tokens.input": "tokens",
    "otel.tokens.output": "tokens",
    "otel.chat_messages": "count",
    "otel.agent_sessions": "count",
}

_ALLOWED_ATTRIBUTES = frozenset({"model", "ide", "client", "agent", "source_scope"})


def _as_timestamp(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=UTC)
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)


def normalize_event(event: dict[str, Any], *, observed_at: datetime) -> list[MetricObservation]:
    """Normalize one OpenTelemetry event into metric observations.

    Expects a simplified OTLP-like envelope:

        {
          "event_type": "model.request" | "token.input" | ...,
          "time_unix_nano": <int> | <iso8601 string>,
          "attributes": {"model": "...", "ide": "...", ...},
          "body": {"value": <number>}  # optional; defaults to 1
        }
    """
    if not isinstance(event, dict):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)

    event_type = event.get("event_type")
    if not isinstance(event_type, str):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)
    metric_key = _METRIC_BY_EVENT_TYPE.get(event_type)
    if metric_key is None:
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)

    try:
        timestamp = _as_timestamp(event.get("time_unix_nano"))
    except (ValueError, TypeError, ProviderError):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None

    attributes = event.get("attributes") or {}
    if not isinstance(attributes, dict):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)
    dimensions = {
        str(key): str(value)
        for key, value in attributes.items()
        if key in _ALLOWED_ATTRIBUTES and value is not None
    }

    body = event.get("body") or {}
    if not isinstance(body, dict):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)
    raw_value = body.get("value", 1)
    try:
        value = Decimal(str(raw_value))
    except Exception:
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
    if not value.is_finite() or value < 0:
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD)

    identity = repr((metric_key, timestamp.isoformat(), sorted(dimensions.items())))
    return [
        MetricObservation(
            idempotency_key=(
                f"{ProviderId.OPENTELEMETRY}:{metric_key}:{timestamp.isoformat()}:"
                f"{sha256(identity.encode()).hexdigest()}"
            ),
            provider_id=ProviderId.OPENTELEMETRY,
            metric_key=metric_key,
            numeric_value=value,
            unit=_UNIT_BY_METRIC[metric_key],
            dimensions=dimensions,
            event_timestamp=timestamp,
            observed_at=observed_at,
        )
    ]


def normalize_events(
    events: list[dict[str, Any]], *, observed_at: datetime
) -> list[MetricObservation]:
    observations: list[MetricObservation] = []
    for event in events:
        observations.extend(normalize_event(event, observed_at=observed_at))
    return observations
