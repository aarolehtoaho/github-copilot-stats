from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.settings import ProviderId


def utc_timestamp(value: object) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timestamp must include a timezone")
    return value.astimezone(UTC)


UtcDatetime = Annotated[datetime, BeforeValidator(utc_timestamp)]
SafeValue = str | int | bool | None
DIMENSIONS = frozenset(
    {
        "model",
        "sku",
        "product",
        "language",
        "feature",
        "ide",
        "client",
        "tool",
        "agent",
        "unit_type",
        "currency",
        "report_type",
        "source_scope",
        "price_per_unit",
    }
)
PROVENANCE_FIELDS = frozenset(
    {"source_type", "source_version", "report_type", "report_granularity", "schema_version"}
)
STRUCTURED_FIELDS = DIMENSIONS | {"count", "available", "missing", "numerator", "denominator"}


class MetricObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=512)
    provider_id: ProviderId
    metric_key: str = Field(min_length=1, max_length=128)
    numeric_value: Decimal | None = Field(default=None, allow_inf_nan=False)
    structured_value: dict[str, SafeValue] | None = None
    unit: str = Field(min_length=1, max_length=64)
    dimensions: dict[str, str] = Field(default_factory=dict)
    period_start: UtcDatetime | None = None
    period_end: UtcDatetime | None = None
    event_timestamp: UtcDatetime | None = None
    source_record_id: str | None = None
    observed_at: UtcDatetime
    source_updated_at: UtcDatetime | None = None
    device_id: str | None = None
    metadata: dict[str, SafeValue] = Field(default_factory=dict)

    @property
    def time_bounds(self) -> tuple[datetime, datetime]:
        lower = self.period_start or self.event_timestamp
        upper = self.period_end or self.event_timestamp
        if lower is None or upper is None:
            raise ValueError("Observation has no complete temporal bounds")
        return lower, upper

    @model_validator(mode="before")
    @classmethod
    def reject_float(cls, values: object) -> object:
        if isinstance(values, dict) and isinstance(values.get("numeric_value"), float):
            raise ValueError("Use Decimal, integer, or decimal text, not binary float")
        return values

    @model_validator(mode="after")
    def validate_envelope(self) -> Self:
        has_period = self.period_start is not None or self.period_end is not None
        if has_period:
            if self.period_start is None or self.period_end is None:
                raise ValueError("Both period boundaries are required")
            if self.period_end <= self.period_start:
                raise ValueError("Period end must follow period start")
        if has_period == (self.event_timestamp is not None):
            raise ValueError("Provide exactly one period interval or event timestamp")
        if self.numeric_value is not None and self.structured_value is not None:
            raise ValueError("Numeric and structured values are mutually exclusive")
        if self.device_id is not None and self.provider_id != ProviderId.OPENTELEMETRY:
            raise ValueError("Device identity is only valid for telemetry")
        if not self.dimensions.keys() <= DIMENSIONS:
            raise ValueError("Unsupported observation dimensions")
        if not self.metadata.keys() <= PROVENANCE_FIELDS:
            raise ValueError("Only allowlisted provenance metadata is accepted")
        if (
            self.structured_value is not None
            and not self.structured_value.keys() <= STRUCTURED_FIELDS
        ):
            raise ValueError("Only allowlisted structured fields are accepted")
        return self
