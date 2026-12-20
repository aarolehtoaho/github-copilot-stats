from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from itertools import permutations

import pytest

from app.database.models import ObservationRow
from app.domain.aggregation import AggregatedStats, aggregate_for_period, aggregate_observations
from app.domain.filters import DimensionFilter, HistoryFilters
from app.domain.observations import MetricObservation
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.settings import ProviderId

JAN = datetime(2026, 1, 1, tzinfo=UTC)
FEB = datetime(2026, 2, 1, tzinfo=UTC)
MAR = datetime(2026, 3, 1, tzinfo=UTC)
COLLECTED = datetime(2026, 12, 19, tzinfo=UTC)


def capabilities(**overrides) -> ProviderCapabilities:
    return ProviderCapabilities(
        **{
            "provider_id": ProviderId.PERSONAL_BILLING,
            "display_name": "Personal billing",
            "supported_metrics": {"tokens.input", "billing.amount.net"},
            "supported_dimensions": {"model", "report_type"},
            "time_granularities": {TimeGranularity.MONTH, TimeGranularity.EVENT},
            "historical_backfill": True,
            "collection_mode": CollectionMode.POLLING,
            **overrides,
        }
    )


def observation(**overrides) -> MetricObservation:
    return MetricObservation(
        **{
            "provider_id": ProviderId.PERSONAL_BILLING,
            "idempotency_key": "jan-model",
            "metric_key": "tokens.input",
            "numeric_value": Decimal("2"),
            "unit": "tokens",
            "dimensions": {"model": "model"},
            "period_start": JAN,
            "period_end": FEB,
            "observed_at": COLLECTED,
            **overrides,
        }
    )


def test_source_and_declared_metric_isolation() -> None:
    rows = [
        observation(),
        observation(provider_id=ProviderId.ORGANISATION, numeric_value=999),
        observation(metric_key="tokens.output", numeric_value=999),
        observation(metric_key="unregistered", numeric_value=999),
    ]
    stats = aggregate_observations(iter(rows), capabilities())
    assert stats.provider_id == ProviderId.PERSONAL_BILLING
    assert [(total.metric_key, total.label, total.value, total.unit) for total in stats.totals] == [
        ("tokens.input", "Tokens: input", Decimal(2), "tokens")
    ]


def test_missing_omitted_and_supported_zero_preserved() -> None:
    rows = [
        observation(numeric_value=0),
        observation(metric_key="billing.amount.net", unit="source_amount", numeric_value=None),
    ]
    stats = aggregate_observations(rows, capabilities())
    assert len(stats.totals) == 1
    assert stats.totals[0].value == 0
    assert stats.first_data_at == JAN


def test_missing_contributor_omits_incomplete_metric_total() -> None:
    rows = [
        observation(),
        observation(idempotency_key="missing", dimensions={"model": "other"}, numeric_value=None),
    ]
    assert aggregate_observations(rows, capabilities()).totals == ()
    assert aggregate_observations(rows, capabilities()).breakdowns == ()
    outside = observation(
        idempotency_key="outside", numeric_value=None, period_start=FEB, period_end=MAR
    )
    assert (
        aggregate_observations([observation(), outside], capabilities(), period_end=FEB)
        .totals[0]
        .value
        == 2
    )


def test_dimension_breakdowns_use_current_filtered_revisions_and_exact_values():
    rows = [
        observation(numeric_value=Decimal("1.1234567890123456789")),
        observation(
            numeric_value=Decimal("2.1234567890123456789"),
            observed_at=COLLECTED + timedelta(seconds=1),
        ),
        observation(
            idempotency_key="feb",
            period_start=FEB,
            period_end=MAR,
            numeric_value=Decimal("3.1234567890123456789"),
        ),
        observation(idempotency_key="other", dimensions={"model": "other"}, numeric_value=0),
    ]
    result = aggregate_observations(rows, capabilities())
    assert [(item.label, item.value) for item in result.breakdowns] == [
        ("model", Decimal("5.2469135780246913578")),
        ("other", Decimal(0)),
    ]
    filtered = aggregate_observations(
        rows,
        capabilities(),
        filters=HistoryFilters(
            exclude=[DimensionFilter(dimension="model", values=["other"])],
        ),
    )
    assert [item.label for item in filtered.breakdowns] == ["model"]
    assert rows[-1].dimensions == {"model": "other"}


def test_empty_has_no_invented_temporal_metadata() -> None:
    for rows in ([], [observation(numeric_value=None)]):
        assert aggregate_observations(rows, capabilities(), period_start=JAN, period_end=MAR) == (
            AggregatedStats(ProviderId.PERSONAL_BILLING, (), None, None, None, None)
        )


def test_exact_sum_independent_of_precision_and_rounding_traps() -> None:
    rows = [
        observation(numeric_value="12345678901234567890.12345678901234567890"),
        observation(
            idempotency_key="feb",
            period_start=FEB,
            period_end=MAR,
            numeric_value="0.00000000000000000001",
        ),
    ]
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        stats = aggregate_observations(rows, capabilities())
    assert str(stats.totals[0].value) == "12345678901234567890.12345678901234567891"


def test_exact_sum_negative_cancellation_and_positive_exponents() -> None:
    rows = [
        observation(numeric_value="1E+30"),
        observation(idempotency_key="b", dimensions={"model": "b"}, numeric_value="-1E+30"),
        observation(idempotency_key="c", dimensions={"model": "c"}, numeric_value="0.01"),
    ]
    with localcontext() as context:
        context.prec = 1
        assert aggregate_observations(rows, capabilities()).totals[0].value == Decimal("0.01")


def test_exact_sum_is_not_limited_by_context_exponents_or_integer_string_limits() -> None:
    rows = [
        observation(numeric_value="1E+5000"),
        observation(idempotency_key="b", dimensions={"model": "b"}, numeric_value=1),
    ]
    with localcontext() as context:
        context.prec = 1
        context.Emax = 9
        result = aggregate_observations(rows, capabilities()).totals[0].value
    assert result.as_tuple().exponent == 0
    assert len(result.as_tuple().digits) == 5001
    assert result.as_tuple().digits[0] == result.as_tuple().digits[-1] == 1


def test_duplicate_identity_latest_wins_regardless_of_input_order() -> None:
    old = observation(numeric_value=9, observed_at=COLLECTED - timedelta(days=1))
    current = observation(numeric_value=3)
    for rows in permutations([old, current, current]):
        stats = aggregate_observations(rows, capabilities())
        assert stats.totals[0].value == 3
        assert stats.last_updated_at == COLLECTED


def test_latest_missing_revision_does_not_resurrect_old_value() -> None:
    rows = [observation(observed_at=COLLECTED - timedelta(days=1)), observation(numeric_value=None)]
    assert aggregate_observations(rows, capabilities()).totals == ()


def test_latest_revision_filtered_before_time_selection() -> None:
    rows = [
        observation(observed_at=COLLECTED - timedelta(days=1)),
        observation(period_start=FEB, period_end=MAR),
    ]
    assert aggregate_observations(rows, capabilities(), period_end=FEB).totals == ()


def test_conflicting_equal_timestamp_revisions_rejected() -> None:
    with pytest.raises(ValueError, match="equal collection timestamps"):
        aggregate_observations([observation(), observation(numeric_value=3)], capabilities())


def test_conflicting_old_revisions_do_not_block_unambiguous_latest_revision() -> None:
    old = COLLECTED - timedelta(days=1)
    rows = [
        observation(observed_at=old),
        observation(observed_at=old, numeric_value=9),
        observation(numeric_value=3),
    ]
    for ordering in permutations(rows):
        assert aggregate_observations(ordering, capabilities()).totals[0].value == 3


def test_disjoint_months_summed_and_metadata_uses_actual_retained_data() -> None:
    rows = [
        observation(source_updated_at=MAR),
        observation(
            idempotency_key="feb",
            period_start=FEB,
            period_end=MAR,
            numeric_value=3,
            observed_at=COLLECTED - timedelta(days=1),
        ),
    ]
    stats = aggregate_observations(
        rows,
        capabilities(),
        period_start=JAN - timedelta(days=1),
        period_end=MAR + timedelta(days=1),
    )
    assert stats.totals[0].value == 5
    assert (stats.period_start, stats.period_end, stats.first_data_at) == (JAN, MAR, JAN)
    assert stats.last_updated_at == COLLECTED


@pytest.mark.parametrize(
    "start,end",
    [(JAN, FEB), (JAN + timedelta(days=1), FEB), (JAN, MAR), (JAN - timedelta(days=1), FEB)],
)
def test_overlapping_distinct_identities_rejected(start, end) -> None:
    rows = [observation(), observation(idempotency_key="other", period_start=start, period_end=end)]
    with pytest.raises(ValueError, match="Overlapping"):
        aggregate_observations(rows, capabilities())


def test_exact_dimensions_and_metric_are_overlap_scopes() -> None:
    rows = [
        observation(),
        observation(idempotency_key="b", dimensions={"model": "b"}),
        observation(metric_key="billing.amount.net", unit="source_amount"),
    ]
    stats = aggregate_observations(rows, capabilities())
    assert [(total.metric_key, total.value) for total in stats.totals] == [
        ("billing.amount.net", Decimal(2)),
        ("tokens.input", Decimal(4)),
    ]


def test_different_units_never_merge_or_overlap() -> None:
    rows = [
        observation(metric_key="billing.amount.net", unit="source_amount"),
        observation(metric_key="billing.amount.net", unit="credits", idempotency_key="b"),
    ]
    stats = aggregate_observations(rows, capabilities())
    assert [(total.unit, total.value) for total in stats.totals] == [
        ("credits", Decimal(2)),
        ("source_amount", Decimal(2)),
    ]


@pytest.mark.parametrize(
    "start,end,expected",
    [
        (JAN, FEB, 1),
        (None, FEB, 1),
        (JAN, None, 1),
        (JAN + timedelta(days=1), FEB, 0),
        (JAN, FEB - timedelta(days=1), 0),
        (FEB, MAR, 0),
        (JAN - timedelta(days=1), JAN, 0),
    ],
)
def test_whole_interval_selection_without_proration(start, end, expected) -> None:
    stats = aggregate_observations(
        [observation()], capabilities(), period_start=start, period_end=end
    )
    assert len(stats.totals) == expected


def test_overlaps_outside_requested_period_do_not_block_retained_data() -> None:
    rows = [observation(), observation(idempotency_key="partial", period_end=MAR)]
    assert aggregate_observations(rows, capabilities(), period_end=FEB).totals[0].value == 2


@pytest.mark.parametrize(
    "timestamp,expected", [(JAN, 1), (FEB, 0), (JAN - timedelta(seconds=1), 0)]
)
def test_minimal_event_selection_is_half_open(timestamp, expected) -> None:
    row = observation(period_start=None, period_end=None, event_timestamp=timestamp)
    stats = aggregate_observations([row], capabilities(), period_start=JAN, period_end=FEB)
    assert len(stats.totals) == expected
    if expected:
        assert stats.period_start == stats.period_end == stats.first_data_at == timestamp


def test_capability_granularity_dimensions_and_fixed_units_validated() -> None:
    cases = [
        (observation(unit="requests"), capabilities()),
        (observation(), capabilities(supported_dimensions=set())),
        (
            observation(period_start=None, period_end=None, event_timestamp=JAN),
            capabilities(time_granularities={TimeGranularity.MONTH}),
        ),
    ]
    for row, caps in cases:
        with pytest.raises(ValueError):
            aggregate_observations([row], caps)


def test_invalid_capability_keys_validated_even_when_empty() -> None:
    with pytest.raises(ValueError, match="registered"):
        aggregate_observations([], capabilities(supported_metrics={"fake.requests"}))
    with pytest.raises(ValueError, match="registered"):
        aggregate_observations([], capabilities(provider_id=ProviderId.ORGANISATION))


@pytest.mark.parametrize("start,end", [(FEB, JAN), (JAN, JAN), (JAN.replace(tzinfo=None), FEB)])
def test_invalid_requested_bounds_rejected(start, end) -> None:
    with pytest.raises(ValueError):
        aggregate_observations([], capabilities(), period_start=start, period_end=end)


def test_orm_rows_share_domain_contract() -> None:
    domain = observation()
    row = ObservationRow(**domain.model_dump(exclude={"metadata"}))
    assert aggregate_observations([row], capabilities()) == aggregate_observations(
        [domain], capabilities()
    )


def test_result_deterministic_across_input_order() -> None:
    rows = [
        observation(),
        observation(idempotency_key="feb", period_start=FEB, period_end=MAR),
        observation(metric_key="billing.amount.net", unit="source_amount"),
    ]
    expected = aggregate_observations(rows, capabilities())
    for ordering in permutations(rows):
        assert aggregate_observations(ordering, capabilities()) == expected


def otel_capabilities(**overrides) -> ProviderCapabilities:
    return ProviderCapabilities(
        **{
            "provider_id": ProviderId.OPENTELEMETRY,
            "display_name": "OpenTelemetry",
            "supported_metrics": {"otel.tokens.input", "otel.tokens.output"},
            "supported_dimensions": {"model"},
            "time_granularities": {TimeGranularity.EVENT},
            "historical_backfill": False,
            "collection_mode": CollectionMode.EVENT_DRIVEN,
            **overrides,
        }
    )


def event(
    metric: str,
    timestamp: datetime,
    value: str | Decimal | None,
    *,
    model: str = "gpt-4",
    idempotency: str | None = None,
) -> MetricObservation:
    return MetricObservation(
        **{
            "provider_id": ProviderId.OPENTELEMETRY,
            "idempotency_key": idempotency or f"{metric}:{timestamp.isoformat()}:{model}",
            "metric_key": metric,
            "numeric_value": Decimal(value) if value is not None else None,
            "unit": "tokens",
            "dimensions": {"model": model},
            "event_timestamp": timestamp,
            "observed_at": timestamp,
        }
    )


def test_event_telemetry_becomes_daily_series_with_gaps() -> None:
    rows = [
        event("otel.tokens.input", datetime(2026, 12, 12, 10, tzinfo=UTC), "100"),
        event("otel.tokens.input", datetime(2026, 12, 12, 23, tzinfo=UTC), "50"),
        event("otel.tokens.input", datetime(2026, 12, 14, 9, tzinfo=UTC), "25"),
    ]
    stats = aggregate_observations(rows, otel_capabilities())
    series = next(item for item in stats.series if item.metric_key == "otel.tokens.input")
    assert [(point.period_start.date(), point.value) for point in series.points] == [
        (datetime(2026, 12, 12, tzinfo=UTC).date(), Decimal("150")),
        (datetime(2026, 12, 13, tzinfo=UTC).date(), None),
        (datetime(2026, 12, 14, tzinfo=UTC).date(), Decimal("25")),
    ]
    assert next(
        total.value for total in stats.totals if total.metric_key == "otel.tokens.input"
    ) == Decimal("175")
    assert all(
        point.period_start == point.period_end - timedelta(days=1) for point in series.points
    )


def test_event_series_respect_interval_window() -> None:
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    rows = [
        event("otel.tokens.input", datetime(2026, 12, 10, 12, tzinfo=UTC), "1000"),
        event("otel.tokens.input", datetime(2026, 12, 12, 10, tzinfo=UTC), "100"),
        event("otel.tokens.input", datetime(2026, 12, 12, 23, tzinfo=UTC), "50"),
        event("otel.tokens.input", datetime(2026, 12, 14, 9, tzinfo=UTC), "25"),
        event("otel.tokens.input", datetime(2026, 12, 19, 13, tzinfo=UTC), "999"),
    ]
    stats = aggregate_for_period(rows, otel_capabilities(), period=7, now=now)
    series = next(item for item in stats.series if item.metric_key == "otel.tokens.input")
    by_day = {point.period_start.date(): point.value for point in series.points}
    assert by_day[datetime(2026, 12, 12).date()] == Decimal("50")
    assert by_day[datetime(2026, 12, 13).date()] is None
    assert by_day[datetime(2026, 12, 14).date()] == Decimal("25")
    assert next(
        total.value for total in stats.totals if total.metric_key == "otel.tokens.input"
    ) == Decimal("75")


def test_event_series_omitted_when_missing_revision_makes_metric_incomplete() -> None:
    rows = [
        event("otel.tokens.input", datetime(2026, 12, 12, 10, tzinfo=UTC), "100"),
        event(
            "otel.tokens.input",
            datetime(2026, 12, 13, 10, tzinfo=UTC),
            None,
            idempotency="missing",
        ),
        event("otel.tokens.output", datetime(2026, 12, 12, 11, tzinfo=UTC), "7"),
    ]
    stats = aggregate_observations(rows, otel_capabilities())
    assert all(total.metric_key != "otel.tokens.input" for total in stats.totals)
    assert all(item.metric_key != "otel.tokens.input" for item in stats.series), (
        "A partial metric must not render a partial chart series"
    )
    assert next(
        total.value for total in stats.totals if total.metric_key == "otel.tokens.output"
    ) == Decimal("7")


def test_filters_apply_before_missing_contributor_logic() -> None:
    rows = [
        observation(idempotency_key="a", dimensions={"model": "A"}, numeric_value=2),
        observation(idempotency_key="b", dimensions={"model": "B"}, numeric_value=3),
        observation(
            idempotency_key="b-missing",
            dimensions={"model": "B"},
            numeric_value=None,
            observed_at=COLLECTED + timedelta(days=1),
        ),
    ]
    assert aggregate_observations(rows, capabilities()).totals == ()
    filters = HistoryFilters(exclude=(DimensionFilter(dimension="model", values=("B",)),))
    stats = aggregate_observations(rows, capabilities(), filters=filters)
    assert [(total.metric_key, total.value) for total in stats.totals] == [
        ("tokens.input", Decimal("2"))
    ]


def test_filters_do_not_change_unfiltered_history() -> None:
    rows = [
        observation(dimensions={"model": "A"}),
        observation(
            idempotency_key="feb",
            period_start=FEB,
            period_end=MAR,
            dimensions={"model": "B"},
            numeric_value=3,
        ),
    ]
    unfiltered = aggregate_observations(rows, capabilities())
    filtered = aggregate_observations(
        rows,
        capabilities(),
        filters=HistoryFilters(include=(DimensionFilter(dimension="model", values=("A",)),)),
    )
    assert unfiltered.totals[0].value == Decimal("5")
    assert filtered.totals[0].value == Decimal("2")


def test_aggregate_for_period_uses_whole_months() -> None:
    rows = [
        observation(dimensions={"model": "A"}),
        observation(
            idempotency_key="feb",
            period_start=FEB,
            period_end=MAR,
            numeric_value=3,
        ),
        observation(
            idempotency_key="mar",
            period_start=MAR,
            period_end=MAR + timedelta(days=28),
            numeric_value=4,
        ),
    ]
    stats = aggregate_for_period(
        rows, capabilities(), period=30, now=datetime(2026, 3, 15, tzinfo=UTC)
    )
    assert stats.totals[0].value == Decimal("7")
    series = next(item for item in stats.series if item.metric_key == "tokens.input")
    assert [point.period_start for point in series.points] == [FEB, MAR]
