"""Create provider-isolated observation storage.

Revision ID: 0001
Revises: None
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def provider_type() -> sa.Enum:
    return sa.Enum(
        "personal_billing",
        "organisation",
        "opentelemetry",
        name="provider_id",
        native_enum=False,
        create_constraint=True,
    )


def upgrade() -> None:
    op.create_table(
        "provider_states",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_id", provider_type(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("selected", sa.Boolean(), nullable=False),
        sa.Column("last_success_at", sa.DateTime()),
        sa.Column("last_attempt_at", sa.DateTime()),
        sa.Column("last_error_code", sa.String(100)),
        sa.Column("source_history_start", sa.DateTime()),
        sa.Column("source_updated_at", sa.DateTime()),
        sa.Column("checkpoint", sa.JSON(), nullable=False),
        sa.UniqueConstraint("provider_id", name="uq_provider_states_provider_id"),
    )
    op.create_table(
        "metric_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_id", provider_type(), nullable=False),
        sa.Column("metric_key", sa.String(255), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("numeric_value", sa.Text()),
        sa.Column("structured_value", sa.JSON(none_as_null=True)),
        sa.Column("unit", sa.String(100), nullable=False),
        sa.Column("dimensions_json", sa.JSON(), nullable=False),
        sa.Column("period_start", sa.DateTime()),
        sa.Column("period_end", sa.DateTime()),
        sa.Column("event_timestamp", sa.DateTime()),
        sa.Column("source_record_id", sa.Text()),
        sa.Column("observed_at", sa.DateTime(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime()),
        sa.Column("device_id", sa.String(255)),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "(period_start IS NOT NULL AND period_end IS NOT NULL "
            "AND period_start < period_end AND event_timestamp IS NULL) OR "
            "(period_start IS NULL AND period_end IS NULL AND event_timestamp IS NOT NULL)",
            name="observation_time",
        ),
        sa.CheckConstraint(
            "numeric_value IS NULL OR structured_value IS NULL", name="observation_value"
        ),
    )
    op.create_index(
        "uq_observation_identity",
        "metric_observations",
        ["provider_id", "metric_key", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "ix_observation_period",
        "metric_observations",
        ["provider_id", "metric_key", "period_start", "period_end"],
    )
    op.create_index(
        "ix_observation_event",
        "metric_observations",
        ["provider_id", "metric_key", "event_timestamp"],
    )
    op.create_index("ix_observation_device", "metric_observations", ["provider_id", "device_id"])
    op.create_table(
        "devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_id", provider_type(), nullable=False),
        sa.Column("device_id", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime()),
        sa.Column("credential_hash", sa.Text(), nullable=False),
        sa.Column("revoked_at", sa.DateTime()),
    )
    op.create_index("uq_device_identity", "devices", ["provider_id", "device_id"], unique=True)
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider_id", provider_type(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime()),
        sa.Column("status", sa.String(50), nullable=False),
        sa.Column("records_received", sa.Integer(), nullable=False),
        sa.Column("records_written", sa.Integer(), nullable=False),
        sa.Column("warnings_count", sa.Integer(), nullable=False),
        sa.Column("sanitized_error", sa.Text()),
        sa.CheckConstraint(
            "records_received >= 0 AND records_written >= 0 AND warnings_count >= 0",
            name="sync_counts",
        ),
    )
    op.create_index("ix_sync_run_provider_started", "sync_runs", ["provider_id", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_sync_run_provider_started", table_name="sync_runs")
    op.drop_table("sync_runs")
    op.drop_index("uq_device_identity", table_name="devices")
    op.drop_table("devices")
    op.drop_index("ix_observation_device", table_name="metric_observations")
    op.drop_index("ix_observation_event", table_name="metric_observations")
    op.drop_index("ix_observation_period", table_name="metric_observations")
    op.drop_index("uq_observation_identity", table_name="metric_observations")
    op.drop_table("metric_observations")
    op.drop_table("provider_states")
