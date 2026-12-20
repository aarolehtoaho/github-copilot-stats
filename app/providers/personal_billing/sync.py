from datetime import UTC, datetime

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.models import ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.settings import ProviderId


class BillingSynchronizer:
    """Commit successful report snapshots and checkpoints together, never failed reports."""

    def __init__(self, engine: Engine, provider: PersonalBillingProvider) -> None:
        if engine.dialect.name not in {"sqlite", "postgresql"}:
            raise ProviderError(ProviderErrorCode.CONFIGURATION)
        self.engine = engine
        self.provider = provider

    async def run(self, *, force: bool = False) -> CollectionResult | None:
        started = self.provider.clock()
        provider_id = ProviderId.PERSONAL_BILLING
        with Session(self.engine) as session, session.begin():
            state = session.scalar(
                select(ProviderState).where(ProviderState.provider_id == provider_id)
            )
            if state is None:
                state = ProviderState(provider_id=provider_id, checkpoint={})
                session.add(state)
            username = state.checkpoint.get("username")
            if username is not None and username != self.provider.username.casefold():
                raise ProviderError(ProviderErrorCode.CONFIGURATION)
            if (
                not force
                and state.last_attempt_at is not None
                and (started - state.last_attempt_at < self.provider.config.sync_interval_delta)
            ):
                return None
            self.provider.checkpoint = dict(state.checkpoint)
            state.last_attempt_at = started
            state.enabled = True
            state.selected = True
            # Keep all prior provider rows, but only one provider is selected for new work.
            for other in session.scalars(
                select(ProviderState).where(ProviderState.provider_id != provider_id)
            ):
                other.selected = False
                other.enabled = False
            run = SyncRun(provider_id=provider_id, started_at=started, status="running")
            session.add(run)
            session.flush()
            run_id = run.id
        try:
            await self.provider.validate_configuration()
            result = await self.provider.collect()
            with Session(self.engine) as session, session.begin():
                state = session.scalars(
                    select(ProviderState).where(ProviderState.provider_id == provider_id)
                ).one()
                repository = ObservationRepository(session, provider_id)
                # Remove deleted rows and newly missing fields only from successful snapshots.
                for key in result.checkpoint or {}:
                    report_type, period = key.split(":", 1)
                    year, month = map(int, period.split("-"))
                    period_start = datetime(year, month, 1, tzinfo=UTC)
                    next_year, next_month_index = divmod(year * 12 + month, 12)
                    period_end = datetime(next_year, next_month_index + 1, 1, tzinfo=UTC)
                    current_keys = {
                        (row.metric_key, row.idempotency_key)
                        for row in result.observations
                        if row.period_start == period_start
                        and row.dimensions["report_type"] == report_type
                    }
                    existing = session.scalars(
                        select(ObservationRow).where(
                            ObservationRow.provider_id == provider_id,
                            ObservationRow.period_start == period_start,
                            ObservationRow.period_end == period_end,
                            ObservationRow.dimensions["report_type"].as_string() == report_type,
                        )
                    )
                    for row in existing:
                        if (row.metric_key, row.idempotency_key) not in current_keys:
                            session.delete(row)
                for row in result.observations:
                    repository.upsert(row)
                state.checkpoint = {
                    **state.checkpoint,
                    **(result.checkpoint or {}),
                    "username": self.provider.username.casefold(),
                }
                state.source_history_start = self.provider.get_health().source_history_start
                state.last_error_code = result.warnings[0].value if result.warnings else None
                if not result.partial:
                    state.last_success_at = result.collection_completed_at
                run = session.scalars(select(SyncRun).where(SyncRun.id == run_id)).one()
                run.completed_at = result.collection_completed_at
                run.status = "partial" if result.partial else "success"
                run.records_received = len(result.observations)
                run.records_written = len(result.observations)
                run.warnings_count = len(result.warnings)
                run.sanitized_error = state.last_error_code
        except (ProviderError, SQLAlchemyError, ValueError) as error:
            code = error.code.value if isinstance(error, ProviderError) else "storage_error"
            with Session(self.engine) as session, session.begin():
                state = session.scalars(
                    select(ProviderState).where(ProviderState.provider_id == provider_id)
                ).one()
                state.last_error_code = code
                run = session.scalars(select(SyncRun).where(SyncRun.id == run_id)).one()
                run.status = "failed"
                run.completed_at = self.provider.clock()
                run.sanitized_error = code
            raise
        return result
