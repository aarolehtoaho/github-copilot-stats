from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.models import ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode
from app.providers.organisation.provider import OrganisationProvider
from app.settings import ProviderId


class OrganisationSynchronizer:
    """Commit successful daily snapshots and checkpoints in one caller-owned transaction."""

    def __init__(self, engine: Engine, provider: OrganisationProvider) -> None:
        if engine.dialect.name not in {"sqlite", "postgresql"}:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        self.engine = engine
        self.provider = provider

    def _identity(self, state: ProviderState) -> dict[str, str]:
        identity = {
            "username": self.provider.username.casefold(),
            "scope": self.provider.scope,
            "target": self.provider.target.casefold(),
        }
        if any(state.checkpoint.get(key, value) != value for key, value in identity.items()):
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        return identity

    async def run(self, *, force: bool = False) -> CollectionResult | None:
        started = self.provider.clock()
        provider_id = ProviderId.ORGANISATION
        with Session(self.engine) as session, session.begin():
            state = session.scalar(
                select(ProviderState).where(ProviderState.provider_id == provider_id)
            )
            if state is None:
                state = ProviderState(provider_id=provider_id, checkpoint={})
                session.add(state)
            identity = self._identity(state)
            if (
                not force
                and state.last_attempt_at is not None
                and started - state.last_attempt_at < self.provider.config.sync_interval_delta
            ):
                return None
            self.provider.checkpoint = dict(state.checkpoint)
            state.last_attempt_at = started
            state.enabled = state.selected = True
            for other in session.scalars(
                select(ProviderState).where(ProviderState.provider_id != provider_id)
            ):
                other.enabled = other.selected = False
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
                self._identity(state)
                repository = ObservationRepository(session, provider_id)
                for key in result.checkpoint or {}:
                    if not key.startswith("day:"):
                        raise ValueError
                    day = date.fromisoformat(key[4:])
                    start = datetime.combine(day, time.min, UTC)
                    end = start + timedelta(days=1)
                    current_keys = {
                        (row.metric_key, row.idempotency_key)
                        for row in result.observations
                        if row.period_start == start
                    }
                    for row in session.scalars(
                        select(ObservationRow).where(
                            ObservationRow.provider_id == provider_id,
                            ObservationRow.period_start == start,
                            ObservationRow.period_end == end,
                            ObservationRow.dimensions["report_type"].as_string() == "users",
                            ObservationRow.dimensions["source_scope"].as_string()
                            == self.provider.scope,
                        )
                    ):
                        if (row.metric_key, row.idempotency_key) not in current_keys:
                            session.delete(row)
                for row in result.observations:
                    repository.upsert(row)
                state.checkpoint = {**state.checkpoint, **(result.checkpoint or {}), **identity}
                state.source_history_start = self.provider.get_health().source_history_start
                state.last_error_code = result.warnings[0].value if result.warnings else None
                if not result.partial:
                    state.last_success_at = result.collection_completed_at
                run = session.scalars(select(SyncRun).where(SyncRun.id == run_id)).one()
                run.completed_at = result.collection_completed_at
                run.status = "partial" if result.partial else "success"
                run.records_received = run.records_written = len(result.observations)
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
                run.completed_at = self.provider.clock()
                run.status = "failed"
                run.sanitized_error = code
            if isinstance(error, ProviderError):
                raise error from None
            raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None
        return result
