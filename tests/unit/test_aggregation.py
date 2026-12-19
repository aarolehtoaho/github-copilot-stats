from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from itertools import permutations

import pytest

from app.database.models import ObservationRow
from app.domain.aggregation import AggregatedStats, aggregate_observations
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
    outside = observation(
        idempotency_key="outside", numeric_value=None, period_start=FEB, period_end=MAR
    )
    assert (
        aggregate_observations([observation(), outside], capabilities(), period_end=FEB)
        .totals[0]
        .value
        == 2
    )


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
