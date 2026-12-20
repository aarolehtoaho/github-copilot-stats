"""Persisted-data presentation with cross-process SQLite cache invalidation."""

from datetime import UTC, datetime
from threading import RLock
from time import monotonic

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.api.schemas import StatsResponse
from app.cards import render_card
from app.config.schema import RootConfig
from app.database.models import Device, ObservationRow, ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.domain.aggregation import aggregate_for_period
from app.providers.base import ProviderErrorCode
from app.providers.capabilities import ProviderCapabilities
from app.settings import AppSettings


class StatsService:
    def __init__(
        self,
        engine: Engine,
        settings: AppSettings,
        config: RootConfig,
        capabilities: ProviderCapabilities,
        identity: dict[str, str] | None = None,
    ):
        self.engine, self.settings, self.config = engine, settings, config
        self.capabilities = capabilities
        self.identity = identity or {"username": settings.username.casefold()}
        self.clock = lambda: datetime.now(UTC)
        self.timer = monotonic
        self.lock = RLock()
        self.connection = None
        self.cached = None
        self.cached_key = None
        self.expires_at = 0.0

    def close(self):
        if self.connection is not None:
            self.connection.close()

    def check_database(self):
        with Session(self.engine) as session:
            # Query the real schema rather than reporting that a URL is configured.
            for model in (ProviderState, ObservationRow, Device, SyncRun):
                session.execute(select(model).limit(0))
            state = session.scalar(
                select(ProviderState).where(
                    ProviderState.provider_id == self.settings.data_provider
                )
            )
            self.check_identity(state)
            return {
                "last_success_at": state.last_success_at.isoformat()
                if state is not None and state.last_success_at
                else None,
                "last_attempt_at": state.last_attempt_at.isoformat()
                if state is not None and state.last_attempt_at
                else None,
                "source_updated_at": state.source_updated_at.isoformat()
                if state is not None and state.source_updated_at
                else None,
                "last_error_code": state.last_error_code
                if state is not None
                and state.last_error_code in {item.value for item in ProviderErrorCode}
                else None,
            }

    def check_identity(self, state):
        if state is not None and any(
            state.checkpoint.get(key, value) != value for key, value in self.identity.items()
        ):
            raise ValueError("Stored source does not match configuration")

    def get(self) -> tuple[StatsResponse, str]:
        with self.lock:
            sqlite = self.engine.dialect.name == "sqlite"
            if sqlite and self.connection is None:
                self.connection = self.engine.connect()
            # data_version must be read on the SAME connection on successive requests.
            # It changes on commits by CLI collectors and other web workers as well.
            revision = (
                self.connection.exec_driver_sql("PRAGMA data_version").scalar_one()
                if sqlite and self.connection is not None
                else None
            )
            now = self.clock()
            key = (revision, self.config.model_dump_json(), now.date())
            if (
                sqlite
                and self.cached is not None
                and self.cached_key == key
                and self.timer() < self.expires_at
            ):
                return self.cached
            with Session(self.engine) as session:
                state = session.scalar(
                    select(ProviderState).where(
                        ProviderState.provider_id == self.settings.data_provider
                    )
                )
                self.check_identity(state)
                observations = ObservationRepository(
                    session, self.settings.selected_provider
                ).list_observations()
                stats = aggregate_for_period(
                    observations,
                    self.capabilities,
                    period=self.config.stats.history.period,
                    now=now,
                    filters=self.config.stats.history.filters,
                )
                latest = session.scalar(
                    select(SyncRun)
                    .where(SyncRun.provider_id == self.settings.data_provider)
                    .order_by(SyncRun.started_at.desc(), SyncRun.id.desc())
                    .limit(1)
                )
                partial = latest is not None and latest.status in {"partial", "failed"}
                code = state.last_error_code if state is not None else None
                warnings = [code] if code in {item.value for item in ProviderErrorCode} else []
            source_config = getattr(self.config.data_source, self.settings.selected_provider.value)
            stale = bool(
                stats.last_updated_at is not None
                and now - stats.last_updated_at > source_config.sync_interval_delta * 2
            )
            if stale:
                warnings.append("stale_data")
            if not stats.totals:
                warnings.append("no_data")
            caps = self.capabilities
            response = StatsResponse(
                username=self.settings.username,
                provider_id=caps.provider_id,
                generated_at=now,
                last_updated_at=stats.last_updated_at,
                first_data_at=stats.first_data_at,
                first_collected_at=stats.first_collected_at,
                last_collected_at=stats.last_collected_at,
                selected_period=self.config.stats.history.period,
                period_start=stats.period_start,
                period_end=stats.period_end,
                history_granularity=sorted(item.value for item in caps.time_granularities),
                capabilities={
                    "display_name": caps.display_name,
                    "supported_metrics": sorted(caps.supported_metrics),
                    "supported_dimensions": sorted(caps.supported_dimensions),
                    "collection_mode": caps.collection_mode.value,
                    "historical_backfill": caps.historical_backfill,
                    "source_history_limitations": list(caps.source_history_limitations),
                },
                metrics=stats.totals,
                series=stats.series,
                breakdowns=stats.breakdowns,
                partial=partial,
                stale=stale,
                warnings=warnings,
            )
            svg = render_card(
                stats,
                caps,
                username=self.settings.username,
                **self.config.card.model_dump(exclude={"sections"}),
                sections=self.config.card.sections,
                partial=partial,
                stale=stale,
            )
            self.cached = response, svg
            self.cached_key = key
            self.expires_at = self.timer() + self.config.api.cache_ttl_seconds
            return self.cached
