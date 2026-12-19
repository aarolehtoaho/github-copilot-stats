from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.base import Base
from app.database.models import Device, ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.settings import ProviderId

NOW = datetime(2026, 12, 19, 12, 30, 45, 123456, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]


def migration_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "app/database/migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


@pytest.fixture
def engine(tmp_path):
    url = f"sqlite:///{tmp_path / 'observations.db'}"
    command.upgrade(migration_config(url), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


def observation(**changes) -> dict:
    return {
        "provider_id": ProviderId.PERSONAL_BILLING,
        "metric_key": "billing.amount.net",
        "idempotency_key": "record-1",
        "numeric_value": Decimal("1.25"),
        "unit": "USD",
        "observed_at": NOW,
        "period_start": NOW - timedelta(days=1),
        "period_end": NOW,
        **changes,
    }


def test_migration_upgrade_downgrade_and_metadata(tmp_path, monkeypatch):
    monkeypatch.delenv("DATA_PROVIDER", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    config = migration_config(url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    with engine.connect() as connection:
        assert set(inspect(connection).get_table_names()) == {
            "alembic_version",
            "provider_states",
            "metric_observations",
            "devices",
            "sync_runs",
        }
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    command.downgrade(config, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    command.upgrade(config, "head")
    assert "metric_observations" in inspect(engine).get_table_names()
    engine.dispose()


@pytest.mark.parametrize(
    "value",
    [
        Decimal("123456789012345678901234567890.123456789012345678901234567890"),
        Decimal("1E-1000"),
        Decimal("-0.00000000000000000000"),
        Decimal("1E+1000"),
    ],
)
def test_exact_decimal_round_trip(engine, value):
    with Session(engine) as session, session.begin():
        ObservationRepository(session, ProviderId.PERSONAL_BILLING).upsert(
            observation(numeric_value=value)
        )
    with Session(engine) as session:
        row = session.scalars(select(ObservationRow)).one()
        assert row.numeric_value.as_tuple() == value.as_tuple()
        assert (
            session.execute(text("SELECT typeof(numeric_value) FROM metric_observations")).scalar()
            == "text"
        )


def test_timezone_restored_as_utc_for_all_tables(engine):
    offset = NOW.astimezone(timezone(timedelta(hours=5, minutes=30)))
    with Session(engine) as session, session.begin():
        ObservationRepository(session, ProviderId.PERSONAL_BILLING).upsert(
            observation(observed_at=offset, source_updated_at=offset)
        )
        session.add_all(
            [
                ProviderState(provider_id=ProviderId.PERSONAL_BILLING, last_success_at=offset),
                Device(
                    device_id="laptop",
                    display_name="Laptop",
                    credential_hash="hash",
                    last_seen_at=offset,
                ),
                SyncRun(
                    provider_id=ProviderId.PERSONAL_BILLING, status="success", started_at=offset
                ),
            ]
        )
    with Session(engine) as session:
        row = session.scalars(select(ObservationRow)).one()
        timestamps = [
            row.observed_at,
            row.source_updated_at,
            row.period_start,
            row.period_end,
            row.created_at,
            session.scalars(select(ProviderState)).one().last_success_at,
            session.scalars(select(Device)).one().last_seen_at,
            session.scalars(select(SyncRun)).one().started_at,
        ]
        assert all(value.tzinfo is UTC for value in timestamps)
        assert row.observed_at == NOW


@pytest.mark.parametrize(
    "field", ["period_start", "period_end", "event_timestamp", "observed_at", "source_updated_at"]
)
def test_naive_datetime_rejected(engine, field):
    with Session(engine) as session:
        with pytest.raises(ValidationError, match="timezone"):
            ObservationRepository(session, ProviderId.PERSONAL_BILLING).upsert(
                observation(**{field: NOW.replace(tzinfo=None)})
            )
        session.rollback()


@pytest.mark.parametrize("value", [1.2, Decimal("NaN"), Decimal("Infinity")])
def test_lossy_or_nonfinite_numeric_input_rejected(engine, value):
    with Session(engine) as session:
        with pytest.raises(ValidationError):
            ObservationRepository(session, ProviderId.PERSONAL_BILLING).upsert(
                observation(numeric_value=value)
            )
        session.rollback()


def test_null_zero_and_structured_values_are_distinct(engine):
    with Session(engine) as session, session.begin():
        repository = ObservationRepository(session, ProviderId.PERSONAL_BILLING)
        repository.upsert(observation(idempotency_key="null", numeric_value=None))
        repository.upsert(observation(idempotency_key="zero", numeric_value=Decimal("0")))
        repository.upsert(
            observation(
                idempotency_key="structured",
                numeric_value=None,
                structured_value={"count": 0, "available": False, "missing": None},
            )
        )
    with Session(engine) as session:
        rows = {
            row.idempotency_key: row
            for row in ObservationRepository(
                session, ProviderId.PERSONAL_BILLING
            ).list_observations()
        }
        assert rows["null"].numeric_value is None
        assert rows["null"].structured_value is None
        assert rows["zero"].numeric_value == Decimal("0")
        assert rows["structured"].structured_value == {
            "count": 0,
            "available": False,
            "missing": None,
        }


def test_domain_schema_and_safe_provenance_round_trip(engine):
    from app.domain.observations import MetricObservation

    schema = MetricObservation(
        **observation(
            dimensions={"model": "Auto", "sku": "premium"},
            source_record_id="report-row-1",
            metadata={"source_version": "2026", "schema_version": 1},
        )
    )
    with Session(engine) as session, session.begin():
        repository = ObservationRepository(session, schema.provider_id)
        first = repository.upsert(schema)
        identity, created_at = first.id, first.created_at
        repeated = repository.upsert(schema.model_dump())
        assert repeated.id == identity and repeated.created_at == created_at
    with Session(engine) as session:
        row = ObservationRepository(session, schema.provider_id).list_observations()[0]
        assert row.numeric_value == schema.numeric_value
        assert row.dimensions == schema.dimensions
        assert row.safe_metadata == schema.metadata
        assert row.source_record_id == schema.source_record_id


def test_upsert_replaces_every_mutable_field_and_preserves_created_at(engine):
    with Session(engine) as session, session.begin():
        repository = ObservationRepository(session, ProviderId.OPENTELEMETRY)
        first = repository.upsert(
            observation(
                provider_id=ProviderId.OPENTELEMETRY,
                dimensions={"model": "original"},
                source_record_id="source-1",
                source_updated_at=NOW,
                device_id="device-1",
                metadata={"schema_version": 1},
            )
        )
        identity, created_at = first.id, first.created_at
    with Session(engine) as session, session.begin():
        repository = ObservationRepository(session, ProviderId.OPENTELEMETRY)
        row = repository.upsert(
            observation(
                provider_id=ProviderId.OPENTELEMETRY,
                numeric_value=None,
                structured_value={"count": 2},
                unit="count",
                period_start=None,
                period_end=None,
                event_timestamp=NOW,
                observed_at=NOW + timedelta(hours=1),
            )
        )
        assert row.id == identity
        assert row.created_at == created_at
        assert row.numeric_value is None
        assert row.structured_value == {"count": 2}
        assert row.unit == "count"
        assert row.dimensions == {} and row.safe_metadata == {}
        assert row.source_record_id is None and row.source_updated_at is None
        assert row.device_id is None and row.period_start is None and row.period_end is None
        assert row.event_timestamp == NOW
        assert row.observed_at == NOW + timedelta(hours=1)
        assert len(repository.list_observations()) == 1


def test_provider_and_metric_isolation(engine):
    with Session(engine) as session, session.begin():
        for provider in ProviderId:
            repository = ObservationRepository(session, provider)
            repository.upsert(observation(provider_id=provider))
            repository.upsert(observation(provider_id=provider, metric_key="other.metric"))
        with pytest.raises(ValueError, match="does not match"):
            ObservationRepository(session, ProviderId.ORGANISATION).upsert(observation())
    with Session(engine) as session:
        for provider in ProviderId:
            rows = ObservationRepository(session, provider).list_observations()
            assert len(rows) == 2
            assert {row.provider_id for row in rows} == {provider}


def test_list_time_dimension_and_device_filters(engine):
    with Session(engine) as session, session.begin():
        repository = ObservationRepository(session, ProviderId.OPENTELEMETRY)
        repository.upsert(
            observation(
                provider_id=ProviderId.OPENTELEMETRY,
                dimensions={"model": "Auto"},
                device_id="laptop",
            )
        )
        for key, instant in [("start", NOW), ("end", NOW + timedelta(hours=1))]:
            repository.upsert(
                observation(
                    provider_id=ProviderId.OPENTELEMETRY,
                    idempotency_key=key,
                    period_start=None,
                    period_end=None,
                    event_timestamp=instant,
                    dimensions={"model": "Auto"},
                    device_id="laptop",
                )
            )
        assert [
            row.idempotency_key
            for row in repository.list_observations(
                start=NOW,
                end=NOW + timedelta(hours=1),
                dimensions={"model": "Auto"},
                device_id="laptop",
                metric_key="billing.amount.net",
            )
        ] == ["start"]
        assert len(repository.list_observations(start=NOW - timedelta(hours=1), end=NOW)) == 1
        assert repository.list_observations(dimensions={"model": "absent"}) == []
        assert repository.list_observations(device_id="absent") == []
        with pytest.raises(ValueError, match="precede"):
            repository.list_observations(start=NOW, end=NOW)


def test_caller_rollback_undoes_insert_and_update(engine):
    with Session(engine) as session, session.begin():
        ObservationRepository(session, ProviderId.PERSONAL_BILLING).upsert(observation())
    with Session(engine) as session:
        repository = ObservationRepository(session, ProviderId.PERSONAL_BILLING)
        repository.upsert(observation(numeric_value=Decimal("9")))
        repository.upsert(observation(idempotency_key="new"))
        assert len(repository.list_observations()) == 2
        session.rollback()
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        assert len(rows) == 1
        assert rows[0].numeric_value == Decimal("1.25")


@pytest.mark.parametrize(
    "changes",
    [
        {"event_timestamp": NOW},
        {"period_start": None},
        {"period_end": None},
        {"period_start": None, "period_end": None},
        {"period_start": NOW},
        {"structured_value": {"count": 1}},
    ],
)
def test_database_enforces_observation_shape(engine, changes):
    with Session(engine) as session:
        with pytest.raises(IntegrityError):
            session.add(ObservationRow(**observation(**changes)))
            session.flush()
        session.rollback()


@pytest.mark.parametrize(
    "changes",
    [
        {"metadata": {"signed_url": "https://private.example/report?token=secret"}},
        {"dimensions": {"prompt": "private prompt"}},
        {"numeric_value": None, "structured_value": {"response_content": "private response"}},
        {"raw_payload": {"secret": "private payload"}},
        {"device_id": "billing-device"},
    ],
)
def test_repository_validates_mapping_before_persistence(engine, changes):
    with Session(engine) as session:
        repository = ObservationRepository(session, ProviderId.PERSONAL_BILLING)
        with pytest.raises(ValidationError):
            repository.upsert(observation(**changes))
        assert repository.list_observations() == []
