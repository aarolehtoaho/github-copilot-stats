import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

from app.config.schema import PersonalBillingConfig
from app.domain.metrics import METRIC_REGISTRY
from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode, ProviderHealth
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.providers.personal_billing.client import BillingClient
from app.providers.personal_billing.normalization import normalize_report
from app.settings import AppSettings, ProviderId


class PersonalBillingProvider:
    def __init__(
        self,
        settings: AppSettings,
        config: PersonalBillingConfig | None = None,
        *,
        client: BillingClient | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if settings.data_provider != ProviderId.PERSONAL_BILLING or not settings.github_token:
            raise ProviderError(ProviderErrorCode.CONFIGURATION)
        self.username = settings.github_username or ""
        self.config = config or PersonalBillingConfig()
        self.client = client or BillingClient(settings.github_token)
        self.clock = clock
        self.checkpoint: Mapping[str, str | int | bool | None] = {}
        self._health = ProviderHealth(provider_id=ProviderId.PERSONAL_BILLING)

    @property
    def report_types(self) -> tuple[str, ...]:
        return tuple(
            report
            for report, enabled in (
                ("ai_credit", self.config.include_ai_credits),
                ("premium_request", self.config.include_premium_requests),
                ("usage", self.config.include_total_usage),
            )
            if enabled
        )

    async def validate_configuration(self) -> None:
        try:
            await self.client.validate_identity(self.username)
        except ProviderError as error:
            self._health.last_error_code = error.code
            raise
        self._health.initialized = True

    def get_capabilities(self) -> ProviderCapabilities:
        metrics = set()
        for key, definition in METRIC_REGISTRY.definitions.items():
            if ProviderId.PERSONAL_BILLING not in definition.provider_ids:
                continue
            if key.startswith("billing.premium_requests."):
                enabled = self.config.include_premium_requests
            elif key.startswith("billing.usage."):
                enabled = self.config.include_total_usage
            else:
                enabled = self.config.include_ai_credits
            if enabled:
                metrics.add(key)
        return ProviderCapabilities(
            provider_id=ProviderId.PERSONAL_BILLING,
            display_name="GitHub Personal Billing",
            supported_metrics=frozenset(metrics),
            supported_dimensions=frozenset(
                {"model", "sku", "product", "unit_type", "report_type", "price_per_unit"}
            ),
            time_granularities=frozenset({TimeGranularity.MONTH}),
            historical_backfill=True,
            collection_mode=CollectionMode.POLLING,
            source_history_limitations=(
                "AI credit and premium request reports expose at most the past 24 months.",
                "Monthly reports may be revised; unavailable fields are omitted.",
                "Total usage requires enhanced billing; source amounts have no assumed currency.",
            ),
        )

    async def collect(self) -> CollectionResult:
        if not self._health.initialized:
            raise ProviderError(ProviderErrorCode.CONFIGURATION)
        started = self.clock()
        self._health.last_attempt_at = started
        observations = []
        warnings = []
        completed_periods: dict[str, str | int | bool | None] = {}
        capabilities = self.get_capabilities()
        current = started.year * 12 + started.month - 1
        for report_type in self.report_types:
            for offset in range(self.config.backfill_months):
                year, month_index = divmod(current - offset, 12)
                month = month_index + 1
                key = f"{report_type}:{year:04d}-{month:02d}"
                previous = self.checkpoint.get(key)
                if offset and isinstance(previous, str):
                    try:
                        last_collected = datetime.fromisoformat(previous)
                        if last_collected.utcoffset() is not None and (
                            timedelta(0) <= started - last_collected < timedelta(days=7)
                        ):
                            continue
                    except ValueError:
                        pass
                try:
                    payload = await self.client.get_report(self.username, report_type, year, month)
                    rows = normalize_report(
                        payload,
                        username=self.username,
                        report_type=report_type,
                        year=year,
                        month=month,
                        observed_at=self.clock(),
                    )
                    for row in rows:
                        capabilities.validate_observation(row)
                    observations.extend(rows)
                    completed_periods[key] = self.clock().isoformat()
                except ProviderError as error:
                    logging.getLogger(__name__).warning(
                        "Billing report collection failed: report=%s period=%04d-%02d code=%s",
                        report_type,
                        year,
                        month,
                        error.code.value,
                    )
                    if error.code in {
                        ProviderErrorCode.AUTHENTICATION,
                        ProviderErrorCode.CONFIGURATION,
                    }:
                        self._health.last_error_code = error.code
                        raise
                    warnings.append(error.code)
                    # Avoid repeating the same permission/availability/rate error for 24 months.
                    if error.code != ProviderErrorCode.INVALID_PAYLOAD:
                        break
        completed = self.clock()
        self._health.last_error_code = warnings[0] if warnings else None
        if not warnings:
            self._health.last_success_at = completed
        first_year, first_month = divmod(current - self.config.backfill_months + 1, 12)
        self._health.source_history_start = datetime(first_year, first_month + 1, 1, tzinfo=UTC)
        return CollectionResult(
            provider_id=ProviderId.PERSONAL_BILLING,
            collection_started_at=started,
            collection_completed_at=completed,
            observations=observations,
            warnings=warnings,
            partial=bool(warnings),
            checkpoint=completed_periods,
        )

    def get_health(self) -> ProviderHealth:
        return self._health.model_copy(deep=True)

    async def aclose(self) -> None:
        await self.client.aclose()
