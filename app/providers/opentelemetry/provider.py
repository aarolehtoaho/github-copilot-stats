from collections.abc import Callable
from datetime import UTC, datetime

from app.config.schema import OpenTelemetryConfig
from app.domain.metrics import METRIC_REGISTRY
from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode, ProviderHealth
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.providers.opentelemetry.client import OpenTelemetryClient
from app.providers.opentelemetry.normalization import normalize_events
from app.settings import AppSettings, ProviderId


class OpenTelemetryProvider:
    """OpenTelemetry event ingestion provider.

    Events are pushed to an ingestion endpoint and buffered in memory.
    Collection drains the buffer into normalized observations. This is an
    event-driven source with no historical backfill.
    """

    def __init__(
        self,
        settings: AppSettings,
        config: OpenTelemetryConfig | None = None,
        *,
        client: OpenTelemetryClient | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if settings.data_provider != ProviderId.OPENTELEMETRY:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        if not settings.otel_ingest_token:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        self.config = config or OpenTelemetryConfig()
        self.client = client or OpenTelemetryClient(settings.otel_ingest_token)
        self.clock = clock
        self._buffer: list[dict] = []
        self._health = ProviderHealth(provider_id=ProviderId.OPENTELEMETRY)

    def ingest(self, event: dict) -> None:
        """Receive one pushed OpenTelemetry event (called by the HTTP handler)."""
        self._buffer.append(event)

    async def validate_configuration(self) -> None:
        self._health.initialized = True

    def get_capabilities(self) -> ProviderCapabilities:
        supported = {
            key
            for key, definition in METRIC_REGISTRY.definitions.items()
            if ProviderId.OPENTELEMETRY in definition.provider_ids
        }
        return ProviderCapabilities(
            provider_id=ProviderId.OPENTELEMETRY,
            display_name="OpenTelemetry Ingestion",
            supported_metrics=frozenset(supported),
            supported_dimensions=frozenset({"model", "ide", "client", "agent", "source_scope"}),
            time_granularities=frozenset({TimeGranularity.EVENT}),
            historical_backfill=False,
            collection_mode=CollectionMode.EVENT_DRIVEN,
            source_history_limitations=(
                "OpenTelemetry is an event stream; no history exists before ingestion is enabled.",
                "Each connected device or profile exports its own events.",
                "Event counts are not equivalent to GitHub billing request counts.",
            ),
        )

    async def collect(self) -> CollectionResult:
        if not self._health.initialized:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        started = self.clock()
        self._health.last_attempt_at = started
        observations = normalize_events(self._buffer, observed_at=started)
        capabilities = self.get_capabilities()
        for row in observations:
            capabilities.validate_observation(row)
        self._buffer.clear()
        completed = self.clock()
        self._health.last_success_at = completed
        return CollectionResult(
            provider_id=ProviderId.OPENTELEMETRY,
            collection_started_at=started,
            collection_completed_at=completed,
            observations=observations,
            partial=False,
            checkpoint={},
        )

    def get_health(self) -> ProviderHealth:
        return self._health.model_copy(deep=True)

    async def aclose(self) -> None:
        await self.client.aclose()
