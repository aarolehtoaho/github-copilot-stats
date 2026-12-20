from datetime import datetime

from pydantic import BaseModel

from app.domain.aggregation import DimensionTotal, MetricSeries, MetricTotal
from app.domain.periods import HistoryPeriod
from app.settings import ProviderId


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
