from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.domain.aggregation import aggregate_observations
from app.domain.periods import resolve_history_interval
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.settings import ProviderId

NOW = datetime(2026, 12, 19, 12, 30, tzinfo=UTC)
MONTH = frozenset({TimeGranularity.MONTH})
DAY = frozenset({TimeGranularity.DAY})
EVENT = frozenset({TimeGranularity.EVENT})


def capabilities(*granularities: TimeGranularity) -> ProviderCapabilities:
    return ProviderCapabilities(
        provider_id=ProviderId.PERSONAL_BILLING,
        display_name="Test",
        supported_metrics=frozenset(),
        supported_dimensions=frozenset(),
        time_granularities=frozenset(granularities),
        historical_backfill=True,
        collection_mode=CollectionMode.POLLING,
    )


def test_all_retains_everything() -> None:
    assert resolve_history_interval("all", NOW, MONTH) == (None, None)


def test_monthly_source_snaps_to_complete_months() -> None:
    start, end = resolve_history_interval(30, NOW, MONTH)
    assert start == datetime(2026, 11, 1, tzinfo=UTC)
    assert end == datetime(2027, 1, 1, tzinfo=UTC)
    short_start, short_end = resolve_history_interval(7, NOW, MONTH)
    assert short_start == datetime(2026, 12, 1, tzinfo=UTC)
    assert short_end == datetime(2027, 1, 1, tzinfo=UTC)


def test_monthly_source_across_year_boundary() -> None:
    start, end = resolve_history_interval(30, datetime(2027, 1, 15, tzinfo=UTC), MONTH)
    assert start == datetime(2026, 12, 1, tzinfo=UTC)
    assert end == datetime(2027, 2, 1, tzinfo=UTC)


def test_daily_source_includes_current_day_and_lookback_days() -> None:
    start, end = resolve_history_interval(7, NOW, DAY)
    assert start == datetime(2026, 12, 13, tzinfo=UTC)
    assert end == datetime(2026, 12, 20, tzinfo=UTC)


def test_event_source_uses_exact_lookback_window() -> None:
    start, end = resolve_history_interval(7, NOW, EVENT)
    assert start == NOW - timedelta(days=7)
    assert end == NOW


def test_period_bounds_are_utc_and_timezone_aware() -> None:
    start, end = resolve_history_interval(
        30,
        datetime(2026, 12, 19, 14, 30, tzinfo=timezone(timedelta(hours=2))),
        MONTH,
    )
    assert start == datetime(2026, 11, 1, tzinfo=UTC)
    assert end == datetime(2027, 1, 1, tzinfo=UTC)


def test_invalid_period_bounds_are_rejected_by_aggregation() -> None:
    with pytest.raises(ValueError, match="Period end must follow period start"):
        aggregate_observations(
            [],
            capabilities(TimeGranularity.MONTH),
            period_start=datetime(2026, 2, 1, tzinfo=UTC),
            period_end=datetime(2026, 1, 1, tzinfo=UTC),
        )
