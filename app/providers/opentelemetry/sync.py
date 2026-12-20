from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.database.models import ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode
from app.providers.opentelemetry.provider import OpenTelemetryProvider
from app.settings import ProviderId


class OpenTelemetrySynchronizer:
    """Commit ingested OpenTelemetry events to local storage in one transaction."""

    def __init__(self, engine: Engine, provider: OpenTelemetryProvider) -> None:
        if engine.dialect.name not in {"sqlite", "postgresql"}:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        self.engine = engine
        self.provider = provider

    async def run(self, *, force: bool = False) -> CollectionResult | None:
        started = self.provider.clock()
        provider_id = ProviderId.OPENTELEMETRY
        with Session(self.engine) as session, session.begin():
            state = session.scalar(
                select(ProviderState).where(ProviderState.provider_id == provider_id)
            )
            if state is None:
                state = ProviderState(provider_id=provider_id, checkpoint={})
                session.add(state)
            if (
                not force
                and state.last_attempt_at is not None
                and started - state.last_attempt_at < self.provider.config.sync_interval_delta
            ):
                return None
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
                repository = ObservationRepository(session, provider_id)
                for row in result.observations:
                    repository.upsert(row)
                state.checkpoint = {**state.checkpoint, **(result.checkpoint or {})}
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
        except (ProviderError, Exception) as error:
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
