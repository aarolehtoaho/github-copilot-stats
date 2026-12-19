"""Official-example/schema-derived fixtures, NOT real captured billing reports.

The monalisa AI Credits/GPT-5 example is adapted to the requested test month;
premium, usage, token-category, and precision data are synthetic schema-derived
edge cases. No fixture establishes live endpoint behavior or plan availability.
"""

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.personal_billing.normalization import normalize_report
from app.settings import ProviderId

FIXTURES = Path(__file__).parents[1] / "fixtures" / "personal_billing"
NOW = datetime(2026, 12, 19, 15, 0, tzinfo=UTC)


def fixture(name: str) -> dict:
    """Load official-example/schema-derived JSON, never a real captured report."""
    return json.loads((FIXTURES / f"{name}.json").read_text(), parse_float=Decimal)


def normalize(payload: dict, report_type: str = "ai_credit", **overrides):
    return normalize_report(
        payload,
        **{
            "username": "monalisa",
            "report_type": report_type,
            "year": 2026,
            "month": 12,
            "observed_at": NOW,
            **overrides,
        },
    )


def assert_invalid(payload, report_type="ai_credit", **overrides):
    with pytest.raises(ProviderError) as caught:
        normalize(payload, report_type, **overrides)
    assert caught.value.code == ProviderErrorCode.INVALID_PAYLOAD
    assert str(caught.value) == "invalid_payload"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_ai_example_maps_quantities_amounts_and_all_token_categories():
    """The official-example-derived fixture is not a real captured report."""
    rows = normalize(fixture("ai_credit_example"))
    values = {row.metric_key: row.numeric_value for row in rows}
    assert values == {
        "billing.ai_credits.gross_quantity": Decimal(100),
        "billing.ai_credits.discount_quantity": Decimal(0),
        "billing.ai_credits.net_quantity": Decimal(100),
        "billing.amount.gross": Decimal(1),
        "billing.amount.discount": Decimal(0),
        "billing.amount.net": Decimal(1),
        "tokens.input": Decimal(300),
        "tokens.output": Decimal(120),
        "tokens.image_input": Decimal(10),
        "tokens.image_output": Decimal(5),
        "tokens.cache_read": Decimal(80),
        "tokens.cache_write": Decimal(20),
    }
    for row in rows:
        assert row.provider_id == ProviderId.PERSONAL_BILLING
        assert row.dimensions == {
            "product": "Copilot",
            "sku": "AI Credits",
            "model": "GPT-5",
            "unit_type": "credits",
            "report_type": "ai_credit",
            "price_per_unit": "0.01",
        }
        assert row.metadata == {
            "source_type": "personal_billing",
            "source_version": "2026-03-10",
            "report_type": "ai_credit",
            "report_granularity": "month",
        }
        assert row.observed_at == NOW
        assert row.event_timestamp is None
        assert row.source_record_id is None
        assert row.structured_value is None
        assert row.unit == (
            "tokens"
            if row.metric_key.startswith("tokens.")
            else "source_amount"
            if row.metric_key.startswith("billing.amount.")
            else "credits"
        )


def test_premium_semantics_are_separate_from_ai_amounts():
    """This premium fixture is synthetic schema-derived, not captured data."""
    payload = fixture("premium_request_example")
    payload["usageItems"][0]["tokenInput"] = "ignored unknown premium field"
    rows = normalize(payload, "premium_request")
    assert {row.metric_key: row.numeric_value for row in rows} == {
        "billing.premium_requests.quantity": Decimal(100),
        "billing.premium_requests.discount_quantity": Decimal(25),
        "billing.premium_requests.net_quantity": Decimal(75),
        "billing.premium_requests.amount.gross": Decimal(4),
        "billing.premium_requests.amount.discount": Decimal(1),
        "billing.premium_requests.amount.net": Decimal(3),
    }
    assert {row.dimensions["model"] for row in rows} == {"Auto / Fusion (preview)"}
    assert all(row.dimensions["report_type"] == "premium_request" for row in rows)
    assert all(
        row.unit == ("source_amount" if ".amount." in row.metric_key else "requests")
        for row in rows
    )


@pytest.mark.parametrize(
    ("year", "month", "end"),
    [
        (2026, 12, datetime(2027, 1, 1, tzinfo=UTC)),
        (2024, 2, datetime(2024, 3, 1, tzinfo=UTC)),
        (2025, 2, datetime(2025, 3, 1, tzinfo=UTC)),
        (2026, 1, datetime(2026, 2, 1, tzinfo=UTC)),
    ],
)
def test_monthly_utc_bounds_include_december_and_leap_year(year, month, end):
    payload = fixture("ai_credit_example")
    payload["timePeriod"] = {"year": year, "month": month}
    rows = normalize(payload, year=year, month=month)
    assert all(row.period_start == datetime(year, month, 1, tzinfo=UTC) for row in rows)
    assert all(row.period_end == end for row in rows)


@pytest.mark.parametrize("report_type", ["ai_credit", "premium_request"])
def test_missing_null_and_zero_are_not_fabricated(report_type):
    payload = fixture("ai_credit_example")
    payload["usageItems"] = [
        {
            "product": "Copilot",
            "sku": "SKU",
            "model": "Model",
            "unitType": "credits",
            "grossAmount": None,
            "discountAmount": 0,
            "netQuantity": None,
        }
    ]
    rows = normalize(payload, report_type)
    assert len(rows) == 1
    assert rows[0].numeric_value == Decimal(0)
    assert "price_per_unit" not in rows[0].dimensions
    payload["usageItems"][0].pop("discountAmount")
    assert normalize(payload, report_type) == []
    payload["usageItems"] = []
    assert normalize(payload, report_type) == []


def test_exact_precision_and_independent_duplicate_totals():
    """Precision fixture is schema-derived edge data, not a captured report."""
    payload = fixture("ai_credit_precision")
    with localcontext() as context:
        context.prec = 3
        rows = normalize(payload)
    assert {row.metric_key: row.numeric_value for row in rows} == {
        "billing.ai_credits.gross_quantity": Decimal(
            "123456789012345678901234567890.123456789012345678901234567891"
        ),
        "tokens.input": Decimal("123456789012345678901234567891"),
    }
    assert {row.dimensions["price_per_unit"] for row in rows} == {"0.12345678901234567890123456789"}
    assert {row.dimensions["model"] for row in rows} == {"Vendor / Model: Experimental"}
    assert len({row.idempotency_key for row in rows}) == 1


def test_duplicate_order_and_identity_are_canonical_and_metric_independent():
    payload = fixture("ai_credit_precision")
    original = deepcopy(payload)
    first = normalize(payload)
    payload["usageItems"].reverse()
    payload = dict(reversed(list(payload.items())))
    second = normalize(payload, username="MONALISA", observed_at=NOW.replace(hour=16))
    assert [(r.metric_key, r.numeric_value, r.idempotency_key) for r in first] == [
        (r.metric_key, r.numeric_value, r.idempotency_key) for r in second
    ]
    dimensions = sorted(first[0].dimensions.items())
    expected = hashlib.sha256(
        json.dumps(
            ["monalisa", "ai_credit", 2026, 12, dimensions],
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    assert {row.idempotency_key for row in first} == {expected}
    assert normalize(original, month=11)[0].idempotency_key != expected
    assert normalize(original, "premium_request")[0].idempotency_key != expected


@pytest.mark.parametrize("missing_value", [None, "absent"])
def test_duplicate_group_with_missing_value_omits_incomplete_total(missing_value):
    payload = fixture("ai_credit_example")
    other = deepcopy(payload["usageItems"][0])
    if missing_value == "absent":
        other.pop("tokenInput")
    else:
        other["tokenInput"] = None
    payload["usageItems"].append(other)
    values = {row.metric_key: row.numeric_value for row in normalize(payload)}
    assert "tokens.input" not in values
    assert values["tokens.output"] == 240


@pytest.mark.parametrize("price", [Decimal("0.02"), None, "absent"])
def test_price_tiers_do_not_collapse(price):
    payload = fixture("ai_credit_example")
    another = deepcopy(payload["usageItems"][0])
    if price == "absent":
        another.pop("pricePerUnit")
    else:
        another["pricePerUnit"] = price
    payload["usageItems"].append(another)
    rows = normalize(payload)
    assert len(rows) == 24
    assert len({row.idempotency_key for row in rows}) == 2
    assert all(
        row.numeric_value == Decimal(100)
        for row in rows
        if row.metric_key == "billing.ai_credits.gross_quantity"
    )


def test_generic_usage_filters_copilot_aggregates_month_and_drops_repository():
    """Usage fixture is schema-derived synthetic edge data, not captured data."""
    payload = fixture("usage_edge_cases")
    original = deepcopy(payload)
    rows = normalize(payload, "usage")
    copilot = [row for row in rows if row.dimensions["product"] == "Copilot"]
    assert {row.metric_key: row.numeric_value for row in copilot} == {
        "billing.usage.quantity": Decimal(5),
        "billing.usage.amount.gross": Decimal("0.05"),
    }
    assert {row.dimensions["product"] for row in rows} == {"Copilot", "cOpIlOt Premium"}
    assert len(rows) == 3
    assert all("model" not in row.dimensions for row in rows)
    assert all(
        row.unit
        == ("source_amount" if ".amount." in row.metric_key else row.dimensions["unit_type"])
        for row in rows
    )
    serialized = json.dumps([row.model_dump(mode="json") for row in rows])
    for forbidden in ["private", "repository", "prompt", "content", "Actions", "USD"]:
        assert forbidden not in serialized
    assert payload == original


def test_unknown_fields_are_ignored_without_retention():
    payload = fixture("ai_credit_example")
    original_rows = normalize(payload)
    payload["authorization"] = "secret-token"
    payload["usageItems"][0].update(
        repositoryName="private/repo",
        content="private content",
        prompt="private prompt",
        currency="USD",
        nested={"payload": "secret"},
    )
    assert normalize(payload) == original_rows


@pytest.mark.parametrize("user", ["MONALISA", "MonALiSa"])
def test_user_comparison_is_case_insensitive(user):
    payload = fixture("ai_credit_example")
    payload["user"] = user
    assert normalize(payload) == normalize(fixture("ai_credit_example"))


@pytest.mark.parametrize("report_type", ["ai_credit", "premium_request", "usage"])
def test_identity_mismatch_is_sanitized_configuration_error(report_type):
    payload = fixture("ai_credit_example")
    if report_type == "usage":
        payload["usageItems"] = []
    payload["user"] = "private-other-user"
    with pytest.raises(ProviderError) as caught:
        normalize(payload, report_type)
    assert caught.value.code == ProviderErrorCode.CONFIGURATION
    assert str(caught.value) == "configuration_error"
    assert "private" not in str(caught.value)


@pytest.mark.parametrize(
    "period",
    [
        {"year": 2025, "month": 12},
        {"year": 2026, "month": 11},
        {"year": 2026, "month": 12, "day": 1},
        {"year": 2025},
        {"year": 2026, "month": 0},
        {"year": 2026, "month": 13},
        {"year": 2026, "month": None},
        {"year": 2026, "day": None},
        {"year": "2026"},
        {"year": True},
        {"month": 12},
        None,
        [],
    ],
)
@pytest.mark.parametrize("report_type", ["ai_credit", "premium_request", "usage"])
def test_period_errors_are_invalid_payload(period, report_type):
    payload = fixture("ai_credit_example")
    if report_type == "usage":
        payload["usageItems"] = []
    payload["timePeriod"] = period
    assert_invalid(payload, report_type)


def test_absent_month_uses_request_scope_but_absent_year_is_invalid():
    payload = fixture("ai_credit_example")
    payload["timePeriod"] = {"year": 2026}
    assert normalize(payload)[0].period_start == datetime(2026, 12, 1, tzinfo=UTC)
    payload["timePeriod"] = {}
    assert_invalid(payload)


@pytest.mark.parametrize(
    "date",
    [
        "2026-11-30",
        "2027-01-01",
        "2026-12-32",
        "not a date",
        "",
        None,
        20261201,
        "2027-01-01T00:00:00Z",
        "2026-12-31T23:30:00-02:00",
    ],
)
def test_usage_dates_are_required_valid_and_within_utc_month(date):
    payload = fixture("usage_edge_cases")
    payload["usageItems"][0]["date"] = date
    assert_invalid(payload, "usage")


def test_usage_dates_validate_even_for_filtered_products_and_leap_day():
    payload = fixture("usage_edge_cases")
    payload["usageItems"] = [payload["usageItems"][3]]
    payload["usageItems"][0]["date"] = "2026-11-01"
    assert_invalid(payload, "usage")
    payload["usageItems"][0].update(product="Copilot", date="2024-02-29")
    assert normalize(payload, "usage", year=2024, month=2)
    payload["usageItems"][0]["date"] = "2025-02-29"
    assert_invalid(payload, "usage", year=2025, month=2)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        None,
        "private payload",
        {},
        {"usageItems": {}},
        {"usageItems": [None]},
        {"usageItems": []},
    ],
)
def test_unsupported_root_and_envelope_shapes(payload):
    assert_invalid(payload)


@pytest.mark.parametrize("field", ["product", "sku", "unitType", "model"])
@pytest.mark.parametrize("value", [None, 1, False, [], {}, "absent"])
def test_required_item_dimensions_are_strict(field, value):
    payload = fixture("ai_credit_example")
    if value == "absent":
        payload["usageItems"][0].pop(field)
    else:
        payload["usageItems"][0][field] = value
    assert_invalid(payload)


@pytest.mark.parametrize(
    "field",
    [
        "pricePerUnit",
        "grossQuantity",
        "discountQuantity",
        "netQuantity",
        "grossAmount",
        "discountAmount",
        "netAmount",
    ],
)
@pytest.mark.parametrize("value", [0.1, True, "0.1", Decimal("NaN"), Decimal("Infinity"), {}])
def test_malformed_numbers_and_binary_floats_are_rejected(field, value):
    payload = fixture("ai_credit_example")
    payload["usageItems"][0][field] = value
    assert_invalid(payload)


@pytest.mark.parametrize(
    "field",
    [
        "tokenInput",
        "tokenOutput",
        "tokenImageInput",
        "tokenImageOutput",
        "tokenCacheRead",
        "tokenCacheWrite",
    ],
)
@pytest.mark.parametrize("value", [-1, 1.0, Decimal("1"), True, "1", [], {}])
def test_malformed_tokens_are_rejected(field, value):
    payload = fixture("ai_credit_example")
    payload["usageItems"][0][field] = value
    assert_invalid(payload)


@pytest.mark.parametrize("value", [1.0, Decimal("1"), "1", True, None])
def test_generic_quantity_requires_json_integer(value):
    payload = fixture("usage_edge_cases")
    payload["usageItems"][0]["quantity"] = value
    assert_invalid(payload, "usage")


@pytest.mark.parametrize(
    "overrides",
    [
        {"report_type": "unknown"},
        {"report_type": None},
        {"report_type": []},
        {"year": True},
        {"year": "2026"},
        {"month": 0},
        {"month": 13},
        {"year": 9999, "month": 12},
        {"username": ""},
        {"observed_at": NOW.replace(tzinfo=None)},
    ],
)
def test_invalid_request_and_observation_inputs_are_sanitized(overrides):
    assert_invalid(fixture("ai_credit_example"), **overrides)


def test_safety_errors_never_render_payload_content():
    payload = fixture("ai_credit_example")
    payload["usageItems"][0]["tokenInput"] = "secret-token private/repository prompt content"
    with pytest.raises(ProviderError) as caught:
        normalize(payload)
    assert repr(caught.value) == "ProviderError('invalid_payload')"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
