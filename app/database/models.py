from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, CheckConstraint, Enum, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, DecimalText, UTCDateTime, utc_now
from app.settings import ProviderId


def provider_type() -> Enum:
    return Enum(
        ProviderId,
        values_callable=lambda enum: [item.value for item in enum],
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        name="provider_id",
    )


class ProviderState(Base):
    __tablename__ = "provider_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[ProviderId] = mapped_column(provider_type(), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    source_history_start: Mapped[datetime | None] = mapped_column(UTCDateTime())
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)


class ObservationRow(Base):
    __tablename__ = "metric_observations"
    __table_args__ = (
        Index(
            "uq_observation_identity", "provider_id", "metric_key", "idempotency_key", unique=True
        ),
        Index("ix_observation_period", "provider_id", "metric_key", "period_start", "period_end"),
        Index("ix_observation_event", "provider_id", "metric_key", "event_timestamp"),
        Index("ix_observation_device", "provider_id", "device_id"),
        CheckConstraint(
            "(period_start IS NOT NULL AND period_end IS NOT NULL "
            "AND period_start < period_end AND event_timestamp IS NULL) OR "
            "(period_start IS NULL AND period_end IS NULL AND event_timestamp IS NOT NULL)",
            name="observation_time",
        ),
        CheckConstraint(
            "numeric_value IS NULL OR structured_value IS NULL", name="observation_value"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[ProviderId] = mapped_column(provider_type())
    metric_key: Mapped[str] = mapped_column(String(255))
    idempotency_key: Mapped[str] = mapped_column(Text)
    numeric_value: Mapped[Decimal | None] = mapped_column(DecimalText())
    structured_value: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    unit: Mapped[str] = mapped_column(String(100))
    dimensions: Mapped[dict[str, str]] = mapped_column("dimensions_json", JSON, default=dict)
    period_start: Mapped[datetime | None] = mapped_column(UTCDateTime())
    period_end: Mapped[datetime | None] = mapped_column(UTCDateTime())
    event_timestamp: Mapped[datetime | None] = mapped_column(UTCDateTime())
    source_record_id: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    device_id: Mapped[str | None] = mapped_column(String(255))
    safe_metadata: Mapped[dict] = mapped_column("metadata_json", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (Index("uq_device_identity", "provider_id", "device_id", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[ProviderId] = mapped_column(
        provider_type(), default=ProviderId.OPENTELEMETRY
    )
    device_id: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    credential_hash: Mapped[str] = mapped_column(Text)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class SyncRun(Base):
    __tablename__ = "sync_runs"
    __table_args__ = (
        Index("ix_sync_run_provider_started", "provider_id", "started_at"),
        CheckConstraint(
            "records_received >= 0 AND records_written >= 0 AND warnings_count >= 0",
            name="sync_counts",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[ProviderId] = mapped_column(provider_type())
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(50))
    records_received: Mapped[int] = mapped_column(Integer, default=0)
    records_written: Mapped[int] = mapped_column(Integer, default=0)
    warnings_count: Mapped[int] = mapped_column(Integer, default=0)
    sanitized_error: Mapped[str | None] = mapped_column(Text)
