"""Source-isolated totals of whole reporting intervals, never prorated quantities."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.database.models import ObservationRow
from app.domain.filters import HistoryFilters
from app.domain.metrics import METRIC_REGISTRY, Aggregation
from app.domain.observations import MetricObservation, utc_timestamp
from app.domain.periods import HistoryPeriod, resolve_history_interval
from app.providers.capabilities import ProviderCapabilities, TimeGranularity
from app.settings import ProviderId


@dataclass(frozen=True)
class MetricTotal:
    metric_key: str
    label: str
    value: Decimal
    unit: str


@dataclass(frozen=True)
class MetricPoint:
    period_start: datetime
    period_end: datetime
    value: Decimal | None


@dataclass(frozen=True)
class MetricSeries:
    metric_key: str
    label: str
    unit: str
    points: tuple[MetricPoint, ...]


@dataclass(frozen=True)
class DimensionTotal:
    metric_key: str
    unit: str
    dimension: str
    label: str
    value: Decimal


@dataclass(frozen=True)
class AggregatedStats:
    provider_id: ProviderId
    totals: tuple[MetricTotal, ...]
    period_start: datetime | None
    period_end: datetime | None
    first_data_at: datetime | None
    last_updated_at: datetime | None
    series: tuple[MetricSeries, ...] = ()
    first_collected_at: datetime | None = None
    last_collected_at: datetime | None = None
    breakdowns: tuple[DimensionTotal, ...] = ()


def _exact_sum(values: Iterable[Decimal]) -> Decimal:
    # Integer coefficients avoid rounding, even under a caller's tiny Decimal context.
    parts = [value.as_tuple() for value in values]
    exponents = []
    for part in parts:
        if not isinstance(part.exponent, int):
            raise ValueError("Only finite decimal values can be summed")
        exponents.append(part.exponent)
    exponent = min(exponents)
    coefficient = 0
    for part, part_exponent in zip(parts, exponents, strict=True):
        digits = 0
        for digit in part.digits:
            digits = digits * 10 + digit
        coefficient += (-1 if part.sign else 1) * digits * 10 ** (part_exponent - exponent)
    result = Decimal(coefficient).as_tuple()
    return Decimal((result.sign, result.digits, exponent))


def aggregate_observations(
    observations: Iterable[MetricObservation | ObservationRow],
    capabilities: ProviderCapabilities,
    *,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
    filters: HistoryFilters | None = None,
) -> AggregatedStats:
    """Aggregate declared additive metrics for exactly one provider.

    Latest observed revisions replace an identity (provider, metric, idempotency key)
    before filtering, including revisions with missing numeric values. Conflicting
    revisions with equal observed timestamps are rejected rather than chosen by input
    order. Dimension filters are then applied to current revisions, never to stored
    observations. Only whole intervals contained by the requested [start, end) are
    retained; monthly reports are not split or prorated. Events use start <= timestamp
    < end. Distinct identities with overlapping intervals for the same metric, unit and
    exact dimensions are rejected. Metadata bounds describe retained data, not the
    request; an event contributes its timestamp to both bounds. Freshness is collection
    time, not an inferred source-update time. Empty results have no temporal metadata.
    Series include event observations on UTC days with gaps for days without values.
    """
    capabilities.validate_metrics()
    start = utc_timestamp(period_start) if period_start is not None else None
    end = utc_timestamp(period_end) if period_end is not None else None
    if start is not None and end is not None and end <= start:
        raise ValueError("Period end must follow period start")

    latest: dict[tuple[str, str], MetricObservation] = {}
    conflicts: set[tuple[str, str]] = set()
    fields = (
        "provider_id",
        "metric_key",
        "idempotency_key",
        "numeric_value",
        "unit",
        "dimensions",
        "period_start",
        "period_end",
        "event_timestamp",
        "observed_at",
        "source_updated_at",
        "device_id",
    )
    for row in observations:
        if (
            row.provider_id != capabilities.provider_id
            or row.metric_key not in capabilities.supported_metrics
        ):
            continue
        observation = MetricObservation(**{field: getattr(row, field) for field in fields})
        identity = (observation.metric_key, observation.idempotency_key)
        previous = latest.get(identity)
        if previous is None or observation.observed_at > previous.observed_at:
            latest[identity] = observation
            conflicts.discard(identity)
        elif observation.observed_at == previous.observed_at and observation != previous:
            conflicts.add(identity)
    if conflicts:
        raise ValueError("Conflicting observation revisions have equal collection timestamps")
    if filters is not None:
        latest = {
            key: observation for key, observation in latest.items() if filters.matches(observation)
        }

    retained: list[MetricObservation] = []
    intervals: dict[tuple[str, str, tuple[tuple[str, str], ...]], list[MetricObservation]] = {}
    values: dict[tuple[str, str], list[Decimal]] = {}
    missing: set[tuple[str, str]] = set()
    point_values: dict[tuple[str, str, datetime, datetime], list[Decimal]] = {}
    missing_points: set[tuple[str, str, datetime, datetime]] = set()
    event_values: dict[tuple[str, str, datetime, datetime], list[Decimal]] = {}
    event_missing: set[tuple[str, str, datetime, datetime]] = set()
    for observation in latest.values():
        capabilities.validate_observation(observation)
        definition = METRIC_REGISTRY.get(observation.metric_key, capabilities.provider_id)
        if definition.aggregation != Aggregation.SUM or not definition.additive:
            raise ValueError("Metric does not support additive totals")
        lower, upper = observation.time_bounds
        if start is not None and lower < start:
            continue
        if end is not None and (
            upper > end or (observation.event_timestamp is not None and upper == end)
        ):
            continue
        if observation.numeric_value is None:
            missing.add((observation.metric_key, observation.unit))
            if observation.period_start is not None:
                missing_points.add((observation.metric_key, observation.unit, lower, upper))
            elif TimeGranularity.EVENT in capabilities.time_granularities:
                day_start = lower.replace(hour=0, minute=0, second=0, microsecond=0)
                event_missing.add(
                    (
                        observation.metric_key,
                        observation.unit,
                        day_start,
                        day_start + timedelta(days=1),
                    )
                )
            continue
        retained.append(observation)
        values.setdefault((observation.metric_key, observation.unit), []).append(
            observation.numeric_value
        )
        if observation.period_start is not None:
            point_values.setdefault(
                (observation.metric_key, observation.unit, lower, upper), []
            ).append(observation.numeric_value)
            group = (
                observation.metric_key,
                observation.unit,
                tuple(sorted(observation.dimensions.items())),
            )
            intervals.setdefault(group, []).append(observation)
        elif TimeGranularity.EVENT in capabilities.time_granularities:
            day_start = lower.replace(hour=0, minute=0, second=0, microsecond=0)
            event_values.setdefault(
                (
                    observation.metric_key,
                    observation.unit,
                    day_start,
                    day_start + timedelta(days=1),
                ),
                [],
            ).append(observation.numeric_value)

    for group in intervals.values():
        ordered = sorted(group, key=lambda observation: observation.time_bounds[0])
        for previous, current in zip(ordered, ordered[1:], strict=False):
            if current.time_bounds[0] < previous.time_bounds[1]:
                raise ValueError("Overlapping observation intervals cannot be aggregated")

    # A known subtotal is not a full total when another retained contributor is unknown.
    for key in missing:
        values.pop(key, None)
    period_metrics = {row.metric_key for row in retained if row.period_start is not None}
    event_metrics = {key[0] for key in event_values.keys() | event_missing}
    series_groups: dict[tuple[str, str], dict[datetime, MetricPoint]] = {}
    for key in event_values.keys() | event_missing:
        metric, unit, lower, upper = key
        if metric in period_metrics:
            continue
        value = None if key in event_missing else _exact_sum(event_values[key])
        series_groups.setdefault((metric, unit), {})[lower] = MetricPoint(lower, upper, value)
    metadata_rows = retained
    retained = [row for row in retained if (row.metric_key, row.unit) not in missing]
    totals = tuple(
        MetricTotal(
            key, METRIC_REGISTRY.get(key, capabilities.provider_id).label, _exact_sum(items), unit
        )
        for (key, unit), items in sorted(values.items())
    )
    for key in point_values.keys() | missing_points:
        metric, unit, lower, upper = key
        value = None if key in missing_points else _exact_sum(point_values[key])
        series_groups.setdefault((metric, unit), {})[lower] = MetricPoint(lower, upper, value)
    series = []
    for (metric, unit), points in sorted(series_groups.items()):
        if (metric, unit) not in values:
            continue
        if not any(point.value is not None for point in points.values()):
            continue
        first_point, last_point = min(points), max(points)
        cursor = first_point
        monthly = TimeGranularity.MONTH in capabilities.time_granularities and all(
            point.period_start.day == 1
            and point.period_start.hour == 0
            and point.period_end
            == point.period_start.replace(
                year=(point.period_start.year * 12 + point.period_start.month) // 12,
                month=(point.period_start.year * 12 + point.period_start.month) % 12 + 1,
                day=1,
            )
            for point in points.values()
        )
        daily = (
            TimeGranularity.DAY in capabilities.time_granularities or metric in event_metrics
        ) and all(
            point.period_end == point.period_start + timedelta(days=1) for point in points.values()
        )
        while cursor <= last_point:
            if monthly:
                next_year, next_month = divmod(cursor.year * 12 + cursor.month, 12)
                following = cursor.replace(year=next_year, month=next_month + 1)
            elif daily:
                following = cursor + timedelta(days=1)
            else:
                break
            points.setdefault(cursor, MetricPoint(cursor, following, None))
            cursor = following
        series.append(
            MetricSeries(
                metric,
                METRIC_REGISTRY.get(metric, capabilities.provider_id).label,
                unit,
                tuple(points[stamp] for stamp in sorted(points)),
            )
        )
    first = min((row.time_bounds[0] for row in metadata_rows), default=None)
    last = max((row.time_bounds[1] for row in metadata_rows), default=None)
    updated = max((row.observed_at for row in metadata_rows), default=None)
    collected = [row.observed_at for row in metadata_rows]
    dimension_values: dict[tuple[str, str, str, str], list[Decimal]] = {}
    for row in retained:
        if row.numeric_value is None:
            raise ValueError("Retained dimension observation is missing its numeric value")
        for dimension in ("model", "language"):
            if dimension in row.dimensions:
                key = (row.metric_key, row.unit, dimension, row.dimensions[dimension])
                dimension_values.setdefault(key, []).append(row.numeric_value)
    breakdowns = tuple(
        DimensionTotal(metric, unit, dimension, label, _exact_sum(items))
        for (metric, unit, dimension, label), items in sorted(dimension_values.items())
    )
    return AggregatedStats(
        capabilities.provider_id,
        totals,
        first,
        last,
        first,
        updated,
        tuple(series),
        min(collected, default=None),
        max(collected, default=None),
        breakdowns,
    )


def aggregate_for_period(
    observations: Iterable[MetricObservation | ObservationRow],
    capabilities: ProviderCapabilities,
    *,
    period: HistoryPeriod,
    now: datetime,
    filters: HistoryFilters | None = None,
) -> AggregatedStats:
    """Aggregate a configured history window using its reporting granularity."""
    start, end = resolve_history_interval(period, now, capabilities.time_granularities)
    return aggregate_observations(
        observations,
        capabilities,
        period_start=start,
        period_end=end,
        filters=filters,
    )
