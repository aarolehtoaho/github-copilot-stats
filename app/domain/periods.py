"""History period selection aligned to each provider's reporting granularity."""

from datetime import datetime, timedelta
from typing import Literal

from app.domain.observations import utc_timestamp
from app.providers.capabilities import TimeGranularity

HistoryPeriod = Literal[7, 14, 28, 30, 90, 180, 365, "all"]


def _start_of_day(value: datetime) -> datetime:
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


def _start_of_month(value: datetime) -> datetime:
    return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month_start(value: datetime) -> datetime:
    if value.month == 12:
        return value.replace(
            year=value.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0
        )
    return value.replace(month=value.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)


def resolve_history_interval(
    period: HistoryPeriod,
    now: datetime,
    granularities: frozenset[TimeGranularity] | set[TimeGranularity],
) -> tuple[datetime | None, datetime | None]:
    """Return half-open [start, end) bounds for a configured history period.

    `all` retains everything stored. Monthly-only sources snap to complete
    monthly reports: the window starts on the first day of the month containing
    the start of the lookback and includes the current month. Daily sources
    include the current day. Event-only sources use an exact lookback window,
    since telemetry has no reporting periods to snap to. Selection never
    creates daily points from monthly observations or prorates quantities.
    """
    current = utc_timestamp(now)
    if period == "all":
        return None, None
    days = int(period)
    if TimeGranularity.MONTH in granularities and TimeGranularity.DAY not in granularities:
        return _start_of_month(current - timedelta(days=days)), _next_month_start(current)
    if TimeGranularity.DAY in granularities:
        return _start_of_day(current - timedelta(days=days - 1)), _start_of_day(
            current + timedelta(days=1)
        )
    return current - timedelta(days=days), current
