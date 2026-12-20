from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta

from app.config.schema import OrganisationConfig
from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode, ProviderHealth
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.providers.organisation.client import OrganisationClient, validate_target
from app.providers.organisation.normalization import FIELDS, normalize_records
from app.providers.personal_billing.client import BillingClient
from app.settings import AppSettings, ProviderId

SOURCE_START = date(2025, 10, 10)


def retention_start(today: date) -> date:
    try:
        year_ago = today.replace(year=today.year - 1)
    except ValueError:
        year_ago = today.replace(year=today.year - 1, day=28)
    return max(SOURCE_START, year_ago)


class OrganisationProvider:
    def __init__(
        self,
        settings: AppSettings,
        config: OrganisationConfig | None = None,
        *,
        client: OrganisationClient | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if settings.data_provider != ProviderId.ORGANISATION or not settings.github_token:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        self.username = settings.github_username or ""
        self.config = config or OrganisationConfig()
        self.scope = "enterprise" if settings.github_enterprise else "organisation"
        self.target = (
            settings.github_enterprise
            or settings.github_organisation
            or (self.config.enterprise if self.scope == "enterprise" else self.config.organisation)
            or ""
        )
        # YAML defaults do not override environment selection, but explicit conflicts are errors.
        if (
            ("scope" in self.config.model_fields_set and self.config.scope != self.scope)
            or (self.scope == "enterprise" and self.config.organisation is not None)
            or (self.scope == "organisation" and self.config.enterprise is not None)
        ):
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        validate_target(self.scope, self.target)
        BillingClient._validate_username(self.username)
        self.clock = clock
        self.client = client or OrganisationClient(
            settings.github_token, download_allowed_hosts=self.config.download_allowed_hosts
        )
        self.checkpoint: Mapping[str, str | int | bool | None] = {}
        self._health = ProviderHealth(provider_id=ProviderId.ORGANISATION)

    async def validate_configuration(self) -> None:
        try:
            validate_target(self.scope, self.target)
            BillingClient._validate_username(self.username)
            if self.config.sync_interval_delta <= timedelta(0):
                raise ValueError
        except (ValueError, ProviderError):
            self._health.last_error_code = ProviderErrorCode.CONFIGURATION
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        # Metrics endpoint performs role/plan/policy checks; no token identity assumption.
        self._health.initialized = True

    def get_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=ProviderId.ORGANISATION,
            display_name="GitHub Organisation / Enterprise Copilot Metrics",
            supported_metrics=frozenset(metric for _, metric, _ in FIELDS),
            supported_dimensions=frozenset({"report_type", "source_scope"}),
            time_granularities=frozenset({TimeGranularity.DAY}),
            historical_backfill=True,
            collection_mode=CollectionMode.POLLING,
            source_history_limitations=(
                "Reports are available from 2025-10-10, within the past year only.",
                "Metrics policy must be enabled and the token must have the scope's metrics role.",
                "Optional unavailable fields are omitted; rolling reports contain daily snapshots.",
            ),
        )

    async def collect(self) -> CollectionResult:
        if not self._health.initialized:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        started = self.clock()
        self._health.last_attempt_at = started
        today = started.astimezone(UTC).date()
        earliest = retention_start(today)
        self._health.source_history_start = datetime.combine(earliest, time.min, UTC)
        observations = {}
        completed_days = {}
        warnings = []
        capabilities = self.get_capabilities()

        async def collect_report(day: date | None) -> bool:
            try:
                report = await self.client.get_report(self.scope, self.target, day)
                start, end = report["report_start_day"], report["report_end_day"]
                if (
                    type(start) is not date
                    or type(end) is not date
                    or not earliest <= start <= end <= today
                    or (day is not None and (start != day or end != day))
                    or (day is None and (end - start).days > 27)
                ):
                    raise ValueError
                rows = normalize_records(
                    report["records"],
                    username=self.username,
                    scope=self.scope,
                    target=self.target,
                    start_day=start,
                    end_day=end,
                    observed_at=self.clock(),
                )
                for row in rows:
                    capabilities.validate_observation(row)
                # Replace overlapping daily snapshots, never sum daily and rolling reports.
                snapshot_days = {
                    start + timedelta(days=offset) for offset in range((end - start).days + 1)
                }
                for key, row in list(observations.items()):
                    if row.period_start.date() in snapshot_days:
                        del observations[key]
                for row in rows:
                    observations[(row.metric_key, row.idempotency_key)] = row
                for successful in snapshot_days:
                    completed_days[f"day:{successful.isoformat()}"] = self.clock().isoformat()
                return True
            except (ValueError, KeyError, TypeError):
                error = ProviderError(ProviderErrorCode.INVALID_PAYLOAD)
            except ProviderError as caught:
                error = caught
            if error.code in {ProviderErrorCode.AUTHENTICATION, ProviderErrorCode.CONFIGURATION}:
                self._health.last_error_code = error.code
                raise error from None
            warnings.append(error.code)
            return False

        await collect_report(None)
        oldest = max(earliest, today - timedelta(days=self.config.backfill_days))
        historical_calls = 0
        for offset in range(1, (today - oldest).days + 1):
            day = today - timedelta(days=offset)
            key = f"day:{day.isoformat()}"
            if key in completed_days:
                continue
            previous = self.checkpoint.get(key)
            if isinstance(previous, str):
                try:
                    verified = datetime.fromisoformat(previous)
                    if verified.utcoffset() is not None and (
                        timedelta(0) <= started - verified < timedelta(days=7)
                    ):
                        continue
                except ValueError:
                    pass
            if historical_calls >= self.config.max_days_per_sync:
                break
            historical_calls += 1
            if not await collect_report(day) and warnings[-1] != ProviderErrorCode.INVALID_PAYLOAD:
                break
        completed = self.clock()
        self._health.last_error_code = warnings[0] if warnings else None
        if not warnings:
            self._health.last_success_at = completed
        return CollectionResult(
            provider_id=ProviderId.ORGANISATION,
            collection_started_at=started,
            collection_completed_at=completed,
            observations=list(observations.values()),
            partial=bool(warnings),
            warnings=warnings,
            checkpoint=completed_days,
        )

    def get_health(self) -> ProviderHealth:
        return self._health.model_copy(deep=True)

    async def aclose(self) -> None:
        await self.client.aclose()
