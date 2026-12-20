"""Migrated SQLite and synthetic official-schema organisation reports, never live GitHub."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.schema import OrganisationConfig
from app.database.models import ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.organisation import (
    OrganisationClient,
    OrganisationProvider,
    OrganisationSynchronizer,
)
from app.settings import AppSettings, ProviderId

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)
DAY = date(2026, 12, 18)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.failures = {}
        self.empty = set()
        self.credits = Decimal("1.00000000000000000001")
        self.include_loc = True

    async def get_report(self, scope, target, day=None):
        self.calls.append((scope, target, day))
        if day in self.failures:
            raise ProviderError(self.failures[day])
        start, end = (DAY - timedelta(days=27), DAY) if day is None else (day, day)
        raw = {
            "user_login": "OCTOCAT",
            "day": end.isoformat(),
            "ai_credits_used": self.credits,
            "user_id": 123,
            "prompt": "private-prompt",
        }
        if self.include_loc:
            raw["loc_added_sum"] = 5
        return {
            "report_start_day": start,
            "report_end_day": end,
            "records": [] if day in self.empty else [raw, raw.copy()],
        }

    async def aclose(self):
        pass


def settings(username="octocat", **values):
    return AppSettings(
        _env_file=None,
        github_username=username,
        data_provider=ProviderId.ORGANISATION,
        github_token="admin-token",
        **({"GITHUB_ORGANISATION": "example-org"} | values),
    )


def provider(client=None, **config):
    return OrganisationProvider(
        settings(),
        OrganisationConfig(backfill_days=config.pop("backfill_days", 28), **config),
        client=client or FakeClient(),
        clock=lambda: NOW,
    )


@pytest.fixture
def engine(tmp_path):
    root = Path(__file__).resolve().parents[2]
    url = f"sqlite:///{tmp_path / 'organisation.db'}"
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "app/database/migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


def test_migrated_storage_daily_snapshot_checkpoints_precision_and_safe_metadata(engine):
    instance = provider()
    result = asyncio.run(OrganisationSynchronizer(engine, instance).run())
    assert not result.partial and len(result.observations) == 2
    assert instance.client.calls == [("organisation", "example-org", None)]
    assert len(result.checkpoint) == 28
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.ORGANISATION).list_observations()
        assert {row.metric_key: row.numeric_value for row in rows} == {
            "org.ai_credits.used": instance.client.credits,
            "org.loc.added": 5,
        }
        assert all(row.period_start.date() == DAY for row in rows)
        assert all(row.period_end - row.period_start == timedelta(days=1) for row in rows)
        assert all(row.source_record_id is None for row in rows)
        assert all(
            row.dimensions == {"report_type": "users", "source_scope": "organisation"}
            for row in rows
        )
        assert "private" not in str([row.safe_metadata for row in rows])
        state = session.scalar(select(ProviderState))
        assert state.checkpoint["username"] == "octocat"
        assert state.checkpoint["scope"] == "organisation"
        assert state.checkpoint["target"] == "example-org"
        assert state.checkpoint[f"day:{DAY}"] == NOW.isoformat()
        assert state.last_success_at == NOW
        assert session.scalar(select(SyncRun)).status == "success"


def test_transport_to_storage_authorized_admin_no_identity_or_signed_url_persistence(engine):
    requests = []

    def api(request):
        requests.append(request)
        assert request.url.path == "/orgs/example-org/copilot/metrics/reports/users-28-day/latest"
        assert request.headers["authorization"] == "Bearer admin-token"
        return httpx.Response(
            200,
            json={
                "report_start_day": "2026-11-21",
                "report_end_day": DAY.isoformat(),
                "download_links": ["https://reports.example.test/x?signature=private-secret"],
            },
        )

    def download(request):
        assert "authorization" not in request.headers
        return httpx.Response(
            200,
            content=(
                b'{"user_login":"other","day":"bad", "ai_credits_used":-99}\n'
                b'{"user_login":"octocat","day":"2026-12-18",'
                b'"ai_credits_used":1.00000000000000000001,"loc_added_sum":0,'
                b'"user_id":999,"repository":"private-repository"}\n'
            ),
        )

    async def run():
        client = OrganisationClient(
            settings().github_token,
            download_allowed_hosts=("reports.example.test",),
            transport=httpx.MockTransport(api),
            download_transport=httpx.MockTransport(download),
        )
        try:
            return await OrganisationSynchronizer(engine, provider(client)).run()
        finally:
            await client.aclose()

    result = asyncio.run(run())
    assert len(requests) == 1 and "private" not in result.model_dump_json()
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.ORGANISATION).list_observations()
        assert {row.metric_key: row.numeric_value for row in rows} == {
            "org.ai_credits.used": Decimal("1.00000000000000000001"),
            "org.loc.added": 0,
        }
        assert "private" not in str(session.scalar(select(ProviderState)).checkpoint)


def test_interval_force_stable_identity_and_missing_field_refresh(engine):
    instance = provider()
    sync = OrganisationSynchronizer(engine, instance)
    asyncio.run(sync.run())
    with Session(engine) as session:
        row = session.scalar(
            select(ObservationRow).where(ObservationRow.metric_key == "org.ai_credits.used")
        )
        original_id, created = row.id, row.created_at
    instance.clock = lambda: NOW + timedelta(hours=1)
    assert asyncio.run(sync.run()) is None
    instance.client.credits = Decimal("2")
    instance.client.include_loc = False
    asyncio.run(sync.run(force=True))
    with Session(engine) as session:
        rows = session.scalars(select(ObservationRow)).all()
        assert len(rows) == 1
        assert rows[0].id == original_id and rows[0].created_at == created
        assert rows[0].numeric_value == 2
    assert len(instance.client.calls) == 2


def test_bounded_backfill_skips_verified_days_then_revisits(engine):
    instance = provider(backfill_days=35, max_days_per_sync=2)
    sync = OrganisationSynchronizer(engine, instance)
    asyncio.run(sync.run())
    assert [call[2] for call in instance.client.calls] == [
        None,
        DAY - timedelta(days=28),
        DAY - timedelta(days=29),
    ]
    instance.clock = lambda: NOW + timedelta(hours=1)
    asyncio.run(sync.run(force=True))
    assert [call[2] for call in instance.client.calls[-3:]] == [
        None,
        DAY - timedelta(days=30),
        DAY - timedelta(days=31),
    ]
    instance.clock = lambda: NOW + timedelta(days=8)
    asyncio.run(sync.run(force=True))
    assert len(instance.client.calls) == 9
    # Latest overlap always replaces rather than adds; every metric/day has one row.
    with Session(engine) as session:
        rows = session.scalars(select(ObservationRow)).all()
        assert len({(row.metric_key, row.idempotency_key) for row in rows}) == len(rows)


def test_retention_prevents_requests_before_source_availability_or_one_year():
    class Early(FakeClient):
        async def get_report(self, scope, target, day=None):
            self.calls.append((scope, target, day))
            return {
                "report_start_day": date(2025, 10, 10) if day is None else day,
                "report_end_day": date(2025, 10, 11) if day is None else day,
                "records": [],
            }

    instance = provider(Early(), backfill_days=365)
    instance.clock = lambda: datetime(2025, 10, 12, tzinfo=UTC)
    asyncio.run(instance.validate_configuration())
    result = asyncio.run(instance.collect())
    assert not result.partial and len(result.checkpoint) == 2
    assert instance.client.calls == [("organisation", "example-org", None)]
    assert instance.get_health().source_history_start.date() == date(2025, 10, 10)


def test_verified_empty_refresh_retains_older_and_other_provider_history(engine):
    instance = provider(backfill_days=29)
    sync = OrganisationSynchronizer(engine, instance)
    asyncio.run(sync.run())
    old_day = DAY - timedelta(days=28)
    with Session(engine) as session, session.begin():
        session.add(
            ProviderState(provider_id=ProviderId.PERSONAL_BILLING, selected=True, enabled=True)
        )
        ObservationRepository(session, ProviderId.PERSONAL_BILLING).upsert(
            {
                "provider_id": ProviderId.PERSONAL_BILLING,
                "metric_key": "billing.usage.quantity",
                "idempotency_key": "billing",
                "numeric_value": 1,
                "unit": "count",
                "period_start": NOW - timedelta(days=1),
                "period_end": NOW,
                "observed_at": NOW,
            }
        )
    instance.client.empty.add(None)
    asyncio.run(sync.run(force=True))
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.ORGANISATION).list_observations()
        assert rows and all(row.period_start.date() == old_day for row in rows)
        assert (
            len(ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations())
            == 1
        )
        state = session.scalar(
            select(ProviderState).where(ProviderState.provider_id == ProviderId.PERSONAL_BILLING)
        )
        assert not state.selected and not state.enabled


def test_partial_report_failure_keeps_failed_day_rows_and_checkpoint(engine):
    instance = provider(backfill_days=45)
    sync = OrganisationSynchronizer(engine, instance)
    asyncio.run(sync.run())
    historical = DAY - timedelta(days=28)
    instance.clock = lambda: NOW + timedelta(days=8)
    instance.client.failures[historical] = ProviderErrorCode.INVALID_PAYLOAD
    instance.client.credits = Decimal("50")
    result = asyncio.run(sync.run(force=True))
    assert result.partial and f"day:{historical}" not in result.checkpoint
    with Session(engine) as session:
        old = session.scalar(
            select(ObservationRow).where(
                ObservationRow.metric_key == "org.ai_credits.used",
                ObservationRow.period_start
                == datetime.combine(historical, datetime.min.time(), UTC),
            )
        )
        assert old.numeric_value != 50
        state = session.scalar(select(ProviderState))
        assert state.checkpoint[f"day:{historical}"] == NOW.isoformat()
        assert state.last_success_at == NOW
        assert session.scalar(select(SyncRun).order_by(SyncRun.id.desc())).status == "partial"


def test_configuration_identity_guard_rejects_username_scope_target_before_calls(engine):
    instance = provider()
    asyncio.run(OrganisationSynchronizer(engine, instance).run())
    for changed_settings in [
        settings("other"),
        settings(GITHUB_ORGANISATION="other-org"),
        settings(GITHUB_ORGANISATION=None, github_enterprise="example-org"),
    ]:
        client = FakeClient()
        changed = OrganisationProvider(
            changed_settings, instance.config, client=client, clock=lambda: NOW
        )
        with pytest.raises(ProviderError) as error:
            asyncio.run(OrganisationSynchronizer(engine, changed).run(force=True))
        assert error.value.code == ProviderErrorCode.CONFIGURATION and client.calls == []


def test_storage_rollback_and_fatal_auth_only_sanitized_operational_state(engine, monkeypatch):
    instance = provider()
    sync = OrganisationSynchronizer(engine, instance)
    asyncio.run(sync.run())
    instance.client.credits = Decimal("999")
    instance.client.include_loc = False
    original = ObservationRepository.upsert

    def fail(repository, row):
        original(repository, row)
        raise SQLAlchemyError("private database details")

    monkeypatch.setattr(ObservationRepository, "upsert", fail)
    with pytest.raises(ProviderError) as error:
        asyncio.run(sync.run(force=True))
    assert str(error.value) == "source_unavailable"
    with Session(engine) as session:
        rows = session.scalars(select(ObservationRow)).all()
        assert len(rows) == 2 and all(row.numeric_value != 999 for row in rows)
        state = session.scalar(select(ProviderState))
        assert state.checkpoint[f"day:{DAY}"] == NOW.isoformat()
        run = session.scalar(select(SyncRun).order_by(SyncRun.id.desc()))
        assert run.status == "failed" and run.sanitized_error == "storage_error"
    instance.client.failures[None] = ProviderErrorCode.AUTHENTICATION
    with pytest.raises(ProviderError) as error:
        asyncio.run(sync.run(force=True))
    assert error.value.code == ProviderErrorCode.AUTHENTICATION
    with Session(engine) as session:
        assert session.scalar(select(SyncRun).order_by(SyncRun.id.desc())).sanitized_error == (
            "authentication_failure"
        )
