from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.domain.filters import DimensionFilter, HistoryFilters
from app.domain.observations import MetricObservation
from app.settings import ProviderId

COLLECTED = datetime(2026, 12, 19, tzinfo=UTC)


def observation(**overrides) -> MetricObservation:
    values = {
        "provider_id": ProviderId.PERSONAL_BILLING,
        "idempotency_key": "jan",
        "metric_key": "tokens.input",
        "numeric_value": Decimal("10"),
        "unit": "tokens",
        "dimensions": {"model": "GPT-5", "language": "python"},
        "period_start": datetime(2026, 1, 1, tzinfo=UTC),
        "period_end": datetime(2026, 2, 1, tzinfo=UTC),
        "observed_at": COLLECTED,
    }
    values.update(overrides)
    return MetricObservation(**values)


def test_include_allowlist_keeps_matching_dimensions_only() -> None:
    filters = HistoryFilters.model_validate(
        {"include": [{"dimension": "model", "values": ["GPT-5"]}]}
    )
    matching = observation()
    other = observation(idempotency_key="other", dimensions={"model": "Auto"})
    missing = observation(idempotency_key="missing", dimensions={"language": "python"})
    assert filters.filter([matching, other, missing]) == [matching]


def test_exclude_denylist_drops_matching_values_and_allows_missing() -> None:
    filters = HistoryFilters.model_validate(
        {"exclude": [{"dimension": "language", "values": ["python"]}]}
    )
    matching = observation()
    other = observation(idempotency_key="other", dimensions={"language": "rust"})
    missing = observation(idempotency_key="missing", dimensions={"model": "GPT-5"})
    assert filters.filter([matching, other, missing]) == [other, missing]


def test_combined_include_and_exclude_rules_are_anded() -> None:
    filters = HistoryFilters(
        include=(DimensionFilter(dimension="model", values=("GPT-5", "GPT-4o")),),
        exclude=(DimensionFilter(dimension="language", values=("plaintext",)),),
    )
    kept = observation()
    excluded_language = observation(
        idempotency_key="lang", dimensions={"model": "GPT-5", "language": "plaintext"}
    )
    other_model = observation(idempotency_key="model", dimensions={"model": "Auto"})
    assert filters.filter([kept, excluded_language, other_model]) == [kept]


def test_filters_do_not_mutate_stored_observations() -> None:
    filters = HistoryFilters(exclude=(DimensionFilter(dimension="model", values=("GPT-5",)),))
    rows = [observation(), observation(idempotency_key="other", dimensions={"model": "Auto"})]
    filtered = filters.filter(rows)
    assert len(filtered) == 1
    assert rows[0].dimensions == {"model": "GPT-5", "language": "python"}
    assert rows[1].dimensions == {"model": "Auto"}


def test_inactive_filters_match_every_observation() -> None:
    rows = [observation(), observation(idempotency_key="other", dimensions={"model": "Auto"})]
    assert HistoryFilters().filter(rows) == rows
    assert not HistoryFilters().active


@pytest.mark.parametrize(
    "rule",
    [
        {"dimension": "unknown", "values": ["x"]},
        {"dimension": "model", "values": []},
        {"dimension": "model", "values": ["x", "x"]},
        {"dimension": "model", "values": [""]},
    ],
)
def test_invalid_filter_rules_are_rejected(rule: dict) -> None:
    with pytest.raises(ValueError):
        HistoryFilters.model_validate({"include": [rule]})


def test_unknown_filter_keys_are_rejected() -> None:
    with pytest.raises(ValueError):
        HistoryFilters.model_validate({"anything": [{"dimension": "model", "values": ["x"]}]})
