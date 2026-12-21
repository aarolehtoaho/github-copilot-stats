"""Exercise sync with synthetic reports following the official billing schema."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.schema import PersonalBillingConfig
from app.database.models import ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.personal_billing.client import BillingClient
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.providers.personal_billing.sync import BillingSynchronizer
from app.settings import AppSettings, ProviderId

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.identities = []
        self.quantity = Decimal("100.00000000000000000001")
        self.failures = {}
        self.empty = set()
        self.include_tokens = True
        self.closed = False

    async def validate_identity(self, username):
        self.identities.append(username)
        if "identity" in self.failures:
            raise ProviderError(self.failures["identity"])

    async def get_report(self, username, report_type, year, month):
        self.calls.append((username, report_type, year, month))
        if report_type in self.failures:
            raise ProviderError(self.failures[report_type])
        if report_type == "usage":
            return {
                "usageItems": [
                    {
                        "date": f"{year:04d}-{month:02d}-01",
                        "product": "Copilot",
                        "sku": "Premium Request",
                        "quantity": 3,
                        "unitType": "requests",
                        "grossAmount": Decimal("1"),
                        "netAmount": Decimal("0"),
                        "repositoryName": "private-repository",
                    }
                ]
            }
        item = {
            "product": "Copilot",
            "sku": "AI Credit" if report_type == "ai_credit" else "Premium Request",
            "model": "Auto / Fusion",
            "unitType": "ai-credits" if report_type == "ai_credit" else "requests",
            "pricePerUnit": Decimal("0.01"),
            "grossQuantity": self.quantity,
            "discountQuantity": self.quantity,
            "netQuantity": Decimal("0"),
            "grossAmount": Decimal("1.00000000000000000001"),
            "discountAmount": Decimal("1.00000000000000000001"),
            "netAmount": Decimal("0"),
        }
        if self.include_tokens and report_type == "ai_credit":
            item["tokenInput"] = 500
        return {
            "timePeriod": {"year": year, "month": month},
            "user": username,
            "usageItems": [] if report_type in self.empty else [item],
        }

    async def aclose(self):
        self.closed = True


def settings(username="octocat"):
    return AppSettings(
        _env_file=None,
        github_username=username,
        data_provider=ProviderId.PERSONAL_BILLING,
        github_token="test-token",
    )


@pytest.fixture
def engine(tmp_path):
    root = Path(__file__).resolve().parents[2]
    url = f"sqlite:///{tmp_path / 'billing.db'}"
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "app/database/migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


def provider(client=None, **config):
    return PersonalBillingProvider(
        settings(),
        PersonalBillingConfig(backfill_months=config.pop("backfill_months", 1), **config),
        client=client or FakeClient(),
        clock=lambda: NOW,
    )


def test_monthly_sync_persists_distinct_metrics_and_checkpoints(engine):
    instance = provider()
    result = asyncio.run(BillingSynchronizer(engine, instance).run())
    assert not result.partial
    assert instance.client.identities == ["octocat"]
    assert len(instance.client.calls) == 2
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        values = {row.metric_key: row.numeric_value for row in rows}
        assert values["billing.ai_credits.gross_quantity"] == instance.client.quantity
        assert values["billing.ai_credits.net_quantity"] == 0
        assert values["billing.amount.net"] == 0
        assert values["billing.premium_requests.quantity"] == instance.client.quantity
        assert values["billing.premium_requests.amount.net"] == 0
        assert values["tokens.input"] == 500
        assert "tokens.output" not in values
        assert all(row.period_start == datetime(2026, 12, 1, tzinfo=UTC) for row in rows)
        state = session.scalar(select(ProviderState))
        assert state.checkpoint["username"] == "octocat"
        assert "ai_credit:2026-12" in state.checkpoint
        assert "premium_request:2026-12" in state.checkpoint
        assert state.last_success_at == NOW
        run = session.scalar(select(SyncRun))
        assert run.status == "success" and run.records_written == len(rows)


def test_opt_in_total_usage_has_separate_metrics_and_no_repository_data(engine):
    instance = provider(
        include_ai_credits=False, include_premium_requests=False, include_total_usage=True
    )
    result = asyncio.run(BillingSynchronizer(engine, instance).run())
    assert not result.partial
    assert all(row.metric_key.startswith("billing.usage.") for row in result.observations)
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        assert {row.metric_key: row.numeric_value for row in rows}["billing.usage.quantity"] == 3
        assert all("private-repository" not in str(row.dimensions) for row in rows)


def test_transport_to_storage_preserves_decimal_and_unknown_fields_are_discarded(engine):
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "OCTOCAT"})
        assert request.url.path == "/users/octocat/settings/billing/ai_credit/usage"
        assert dict(request.url.params) == {"year": "2026", "month": "12"}
        return httpx.Response(
            200,
            content=b"""{
            "timePeriod": {"year": 2026, "month": 12}, "user": "octocat",
            "usageItems": [{"product": "Copilot", "sku": "AI Credit", "model": "Auto",
                "unitType": "ai-credits", "grossQuantity": 100.00000000000000000001,
                "netAmount": 0, "tokenInput": 9007199254740993,
                "unknownPayload": {"prompt": "private content"}}]
        }""",
        )

    async def run():
        config = settings()
        client = BillingClient(config.github_token, transport=httpx.MockTransport(respond))
        instance = provider(client, include_premium_requests=False)
        try:
            return await BillingSynchronizer(engine, instance).run()
        finally:
            await client.aclose()

    result = asyncio.run(run())
    assert len(requests) == 2 and not result.partial
    assert "private content" not in result.model_dump_json()
    with Session(engine) as session:
        values = {
            row.metric_key: row.numeric_value
            for row in ObservationRepository(
                session, ProviderId.PERSONAL_BILLING
            ).list_observations()
        }
        assert values["billing.ai_credits.gross_quantity"] == Decimal("100.00000000000000000001")
        assert values["tokens.input"] == 9007199254740993


def test_due_interval_and_force_preserve_observation_identity(engine):
    instance = provider()
    synchronizer = BillingSynchronizer(engine, instance)
    asyncio.run(synchronizer.run())
    with Session(engine) as session:
        original = session.scalar(
            select(ObservationRow).where(ObservationRow.metric_key == "tokens.input")
        )
        original_id, created_at = original.id, original.created_at
    instance.clock = lambda: NOW + timedelta(hours=1)
    assert asyncio.run(synchronizer.run()) is None
    assert len(instance.client.calls) == 2
    instance.client.quantity = Decimal("200.00000000000000000001")
    assert not asyncio.run(synchronizer.run(force=True)).partial
    with Session(engine) as session:
        row = session.scalar(
            select(ObservationRow).where(ObservationRow.metric_key == "tokens.input")
        )
        assert row.id == original_id and row.created_at == created_at
        assert (
            session.scalar(
                select(ObservationRow).where(
                    ObservationRow.metric_key == "billing.ai_credits.gross_quantity"
                )
            ).numeric_value
            == instance.client.quantity
        )


def test_backfill_is_bounded_and_checkpoints_skip_recent_historical_months(engine):
    instance = provider(backfill_months=24, include_premium_requests=False)
    synchronizer = BillingSynchronizer(engine, instance)
    asyncio.run(synchronizer.run())
    assert len(instance.client.calls) == 24
    assert instance.client.calls[-1][-2:] == (2025, 1)
    instance.clock = lambda: NOW + timedelta(hours=6)
    asyncio.run(synchronizer.run())
    assert len(instance.client.calls) == 25
    assert instance.client.calls[-1][-2:] == (2026, 12)
    instance.clock = lambda: NOW + timedelta(days=8)
    asyncio.run(synchronizer.run())
    assert len(instance.client.calls) == 49


def test_successful_empty_refresh_removes_only_its_report(engine):
    instance = provider()
    synchronizer = BillingSynchronizer(engine, instance)
    asyncio.run(synchronizer.run())
    instance.client.empty.add("ai_credit")
    asyncio.run(synchronizer.run(force=True))
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        assert rows
        assert {row.dimensions["report_type"] for row in rows} == {"premium_request"}


def test_refresh_removes_newly_absent_fields(engine):
    instance = provider()
    synchronizer = BillingSynchronizer(engine, instance)
    asyncio.run(synchronizer.run())
    instance.client.include_tokens = False
    asyncio.run(synchronizer.run(force=True))
    with Session(engine) as session:
        assert (
            session.scalar(
                select(ObservationRow).where(ObservationRow.metric_key == "tokens.input")
            )
            is None
        )
        assert (
            session.scalar(
                select(ObservationRow).where(ObservationRow.metric_key == "billing.amount.net")
            )
            is not None
        )


def test_partial_failure_preserves_previous_report_rows_and_checkpoint(engine):
    instance = provider()
    synchronizer = BillingSynchronizer(engine, instance)
    asyncio.run(synchronizer.run())
    instance.clock = lambda: NOW + timedelta(hours=6)
    instance.client.failures["premium_request"] = ProviderErrorCode.UNSUPPORTED
    instance.client.quantity = Decimal("200")
    result = asyncio.run(synchronizer.run())
    assert result.partial and result.warnings == [ProviderErrorCode.UNSUPPORTED]
    with Session(engine) as session:
        state = session.scalar(select(ProviderState))
        assert state.last_success_at == NOW
        assert state.checkpoint["premium_request:2026-12"] == NOW.isoformat()
        assert state.checkpoint["ai_credit:2026-12"] == instance.clock().isoformat()
        assert session.scalar(
            select(ObservationRow).where(
                ObservationRow.metric_key == "billing.premium_requests.quantity"
            )
        ).numeric_value != Decimal("200")
        assert session.scalar(select(SyncRun).order_by(SyncRun.id.desc())).status == "partial"


def test_initial_invalid_report_commits_valid_reports_and_logs_safe_scope(engine, caplog):
    client = FakeClient()
    client.failures["premium_request"] = ProviderErrorCode.INVALID_PAYLOAD
    result = asyncio.run(BillingSynchronizer(engine, provider(client)).run())
    assert result.partial and result.observations
    assert result.warnings == [ProviderErrorCode.INVALID_PAYLOAD]
    with Session(engine) as session:
        state = session.scalar(select(ProviderState))
        assert state.last_success_at is None
        assert state.last_attempt_at == NOW
        assert state.last_error_code == "invalid_payload"
        assert "ai_credit:2026-12" in state.checkpoint
        assert "premium_request:2026-12" not in state.checkpoint
        assert session.scalar(select(SyncRun)).status == "partial"
    assert "report=premium_request period=2026-12 code=invalid_payload" in caplog.text
    assert "octocat" not in caplog.text and "test-token" not in caplog.text


def test_identity_failure_writes_only_sanitized_operational_state(engine):
    client = FakeClient()
    client.failures["identity"] = ProviderErrorCode.AUTHENTICATION
    instance = provider(client)
    with pytest.raises(ProviderError):
        asyncio.run(BillingSynchronizer(engine, instance).run())
    assert client.calls == []
    with Session(engine) as session:
        assert session.scalars(select(ObservationRow)).all() == []
        state = session.scalar(select(ProviderState))
        assert state.checkpoint == {} and state.last_error_code == "authentication_failure"
        run = session.scalar(select(SyncRun))
        assert run.status == "failed" and run.sanitized_error == "authentication_failure"


def test_switching_username_is_rejected_before_network_calls(engine):
    instance = provider()
    asyncio.run(BillingSynchronizer(engine, instance).run())
    client = FakeClient()
    changed = PersonalBillingProvider(
        settings("other-user"), instance.config, client=client, clock=lambda: NOW
    )
    with pytest.raises(ProviderError) as error:
        asyncio.run(BillingSynchronizer(engine, changed).run(force=True))
    assert error.value.code == ProviderErrorCode.CONFIGURATION
    assert client.calls == [] and client.identities == []


def test_storage_failure_rolls_back_snapshots_and_checkpoints(engine, monkeypatch):
    instance = provider()
    synchronizer = BillingSynchronizer(engine, instance)
    asyncio.run(synchronizer.run())
    instance.clock = lambda: NOW + timedelta(hours=6)
    instance.client.quantity = Decimal("999")
    instance.client.include_tokens = False
    original = ObservationRepository.upsert
    calls = 0

    def fail_after_one_write(repository, observation):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise SQLAlchemyError("private internal details")
        return original(repository, observation)

    monkeypatch.setattr(ObservationRepository, "upsert", fail_after_one_write)
    with pytest.raises(SQLAlchemyError):
        asyncio.run(synchronizer.run())
    with Session(engine) as session:
        assert session.scalar(
            select(ObservationRow).where(
                ObservationRow.metric_key == "billing.ai_credits.gross_quantity"
            )
        ).numeric_value != Decimal("999")
        assert (
            session.scalar(
                select(ObservationRow).where(ObservationRow.metric_key == "tokens.input")
            )
            is not None
        )
        state = session.scalar(select(ProviderState))
        assert state.last_success_at == NOW
        assert state.checkpoint["ai_credit:2026-12"] == NOW.isoformat()
        run = session.scalar(select(SyncRun).order_by(SyncRun.id.desc()))
        assert run.status == "failed" and run.sanitized_error == "storage_error"


def test_other_provider_history_is_retained_but_deselected(engine):
    with Session(engine) as session, session.begin():
        session.add(ProviderState(provider_id=ProviderId.ORGANISATION, selected=True, enabled=True))
        ObservationRepository(session, ProviderId.ORGANISATION).upsert(
            {
                "provider_id": ProviderId.ORGANISATION,
                "metric_key": "org.example",
                "idempotency_key": "org-row",
                "numeric_value": 1,
                "unit": "count",
                "period_start": datetime(2026, 12, 1, tzinfo=UTC),
                "period_end": datetime(2027, 1, 1, tzinfo=UTC),
                "observed_at": NOW,
                "dimensions": {"report_type": "ai_credit"},
            }
        )
    asyncio.run(BillingSynchronizer(engine, provider()).run())
    with Session(engine) as session:
        state = session.scalar(
            select(ProviderState).where(ProviderState.provider_id == ProviderId.ORGANISATION)
        )
        assert not state.selected and not state.enabled
        assert len(ObservationRepository(session, ProviderId.ORGANISATION).list_observations()) == 1


def test_provider_capabilities_are_configuration_specific_and_health_is_safe():
    instance = provider(include_ai_credits=False)
    capabilities = instance.get_capabilities()
    capabilities.validate_metrics()
    assert all(
        key.startswith("billing.premium_requests.") for key in capabilities.supported_metrics
    )
    assert capabilities.historical_backfill
    assert "test-token" not in instance.get_health().model_dump_json()
    with pytest.raises(ProviderError):
        asyncio.run(instance.collect())
    asyncio.run(instance.validate_configuration())
    asyncio.run(instance.collect())
    assert instance.get_health().initialized
    assert instance.get_health().last_success_at == NOW
    asyncio.run(instance.aclose())
    assert instance.client.closed


@pytest.mark.parametrize("interval", ["0h", "5m", "1s", "oops", "999999999d"])
def test_invalid_sync_intervals_are_rejected(interval):
    with pytest.raises(ValueError):
        PersonalBillingConfig(sync_interval=interval)


def test_no_report_or_excessive_backfill_is_rejected():
    with pytest.raises(ValueError):
        PersonalBillingConfig(include_ai_credits=False, include_premium_requests=False)
    with pytest.raises(ValueError):
        PersonalBillingConfig(backfill_months=25)
