from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.config.schema import (
    ApiConfig,
    AppConfig,
    CardConfig,
    OpenTelemetryConfig,
    PersonalBillingConfig,
    StatsConfig,
)
from app.domain.aggregation import DimensionTotal, MetricSeries, MetricTotal
from app.domain.periods import HistoryPeriod
from app.settings import ProviderId


class PublicOrganisationConfig(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope: Literal["organisation", "enterprise"]
    sync_interval: str
    backfill_days: int
    max_days_per_sync: int


class PublicDataSourceConfig(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: ProviderId
    personal_billing: PersonalBillingConfig
    organisation: PublicOrganisationConfig
    opentelemetry: OpenTelemetryConfig


class PublicConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    app: AppConfig
    data_source: PublicDataSourceConfig
    stats: StatsConfig
    card: CardConfig
    api: ApiConfig


class StatsResponse(BaseModel):
    username: str
    provider_id: ProviderId
    generated_at: datetime
    last_updated_at: datetime | None
    first_data_at: datetime | None
    first_collected_at: datetime | None
    last_collected_at: datetime | None
    selected_period: HistoryPeriod
    period_start: datetime | None
    period_end: datetime | None
    history_granularity: list[str]
    capabilities: dict
    metrics: tuple[MetricTotal, ...]
    series: tuple[MetricSeries, ...]
    breakdowns: tuple[DimensionTotal, ...]
    partial: bool
    stale: bool
    warnings: list[str]
