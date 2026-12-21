from datetime import UTC, datetime
from decimal import Decimal
from xml.etree import ElementTree as ET

import pytest

from app.cards import render_card
from app.config.schema import CardConfig, CardSectionsConfig
from app.domain.aggregation import AggregatedStats, DimensionTotal, MetricTotal
from app.providers.capabilities import CollectionMode, ProviderCapabilities, TimeGranularity
from app.settings import ProviderId

NOW = datetime(2026, 12, 19, tzinfo=UTC)
NS = {"svg": "http://www.w3.org/2000/svg"}


def capabilities(**overrides) -> ProviderCapabilities:
    return ProviderCapabilities(
        **{
            "provider_id": ProviderId.PERSONAL_BILLING,
            "display_name": "GitHub Personal Billing",
            "supported_metrics": {
                "tokens.input",
                "billing.amount.gross",
                "billing.amount.discount",
                "billing.amount.net",
                "billing.ai_credits.gross_quantity",
                "billing.premium_requests.quantity",
                "billing.premium_requests.amount.net",
                "billing.usage.amount.net",
            },
            "time_granularities": {TimeGranularity.MONTH},
            "historical_backfill": True,
            "collection_mode": CollectionMode.POLLING,
            **overrides,
        }
    )


def stats(totals=None, **overrides) -> AggregatedStats:
    return AggregatedStats(
        **{
            "provider_id": ProviderId.PERSONAL_BILLING,
            "totals": (MetricTotal("tokens.input", "Tokens: input", Decimal(0), "tokens"),)
            if totals is None
            else tuple(totals),
            "period_start": NOW,
            "period_end": NOW,
            "first_data_at": NOW,
            "last_updated_at": NOW,
            **overrides,
        }
    )


def text(svg: str) -> str:
    return " ".join(ET.fromstring(svg).itertext())


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("layout", ["compact", "default", "full"])
def test_standalone_xml_accessibility_and_layouts(theme, layout) -> None:
    svg = render_card(stats(), capabilities(), username="alice", theme=theme, layout=layout)
    root = ET.fromstring(svg)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.attrib["role"] == "img"
    assert root.attrib["viewBox"] == f"0 0 {root.attrib['width']} {root.attrib['height']}"
    assert root.find("svg:title", NS).text == "alice - GitHub Personal Billing"
    assert root.find("svg:desc", NS).text
    assert root.attrib["aria-labelledby"] == "card-title card-desc"
    assert "Tokens: input: 0 tokens" in text(svg)
    assert ("Data period:" in text(svg)) == (layout == "full")
    assert "Collected: 2026-12-19T00:00:00+00:00" in text(svg)
    expected_background = "#101820" if theme == "dark" else "#ffffff"
    assert root.find("svg:rect", NS).attrib["fill"] == expected_background


def test_xml_escape_all_user_and_source_strings_and_no_injected_nodes() -> None:
    hostile = '<script x="a">& evil</script>'
    value = MetricTotal("billing.amount.net", hostile, Decimal(3), hostile)
    svg = render_card(stats([value]), capabilities(display_name=hostile), username=hostile)
    root = ET.fromstring(svg)
    assert hostile in root.find("svg:title", NS).text
    assert hostile in text(svg)
    assert "&lt;script" in svg and "&amp;" in svg and "&#34;" in svg
    assert not root.findall(".//svg:script", NS)
    assert not root.findall(".//svg:a", NS)
    assert not root.findall(".//svg:image", NS)
    assert "Billing amount: net: 3" in text(svg)


def test_forbidden_xml_controls_and_surrogates_are_removed() -> None:
    svg = render_card(stats(), capabilities(), username="alice\x00\x01\ud800\nname")
    assert "alice name" in text(svg)


def test_deterministic_output_and_total_order() -> None:
    a = MetricTotal("tokens.input", "ignored", Decimal(1), "tokens")
    b = MetricTotal("billing.amount.net", "ignored", Decimal("1.01"), "source_amount")
    first = render_card(stats([a, b]), capabilities(), username="alice")
    assert first == render_card(stats([b, a]), capabilities(), username="alice")
    assert first == render_card(stats([a, b]), capabilities(), username="alice")


@pytest.mark.parametrize("layout", ["compact", "default", "full"])
def test_empty_state_has_no_unsupported_placeholders_or_fabricated_updates(layout) -> None:
    svg = render_card(stats([]), capabilities(), username="alice", layout=layout)
    content = text(svg)
    assert "No data collected" in content
    for absent in ("Tokens:", "Premium", "AI Credits", "Collected:", "Data period:", "requests: 0"):
        assert absent not in content


def test_capability_gating_applies_to_prebuilt_stats() -> None:
    totals = [
        MetricTotal("tokens.input", "Tokens: input", Decimal(0), "tokens"),
        MetricTotal("tokens.output", "Unsupported", Decimal(100), "tokens"),
        MetricTotal("fake.requests", "Fake requests", Decimal(100), "requests"),
    ]
    content = text(render_card(stats(totals), capabilities(), username="alice"))
    assert "Tokens: input: 0 tokens" in content
    assert "Unsupported" not in content and "Fake" not in content and "100" not in content
    empty = render_card(stats(totals), capabilities(supported_metrics=set()), username="alice")
    assert "No data collected" in text(empty)


def test_gross_discount_net_and_report_families_remain_distinct() -> None:
    totals = [
        MetricTotal(key, "misleading net", Decimal(value), "source_amount")
        for key, value in [
            ("billing.amount.gross", 5),
            ("billing.amount.discount", 2),
            ("billing.amount.net", 3),
            ("billing.premium_requests.amount.net", 3),
            ("billing.usage.amount.net", 3),
        ]
    ]
    totals += [
        MetricTotal("billing.ai_credits.gross_quantity", "ignored", Decimal(7), "credits"),
        MetricTotal("billing.premium_requests.quantity", "ignored", Decimal(2), "requests"),
    ]
    content = text(render_card(stats(totals), capabilities(), username="alice"))
    for expected in (
        "Billing amount: gross: 5 source_amount",
        "Billing amount: discount: 2 source_amount",
        "Billing amount: net: 3 source_amount",
        "AI credit billing",
        "Premium Requests amount: net: 3 source_amount",
        "Usage amount: net: 3 source_amount",
        "AI credits",
        "Premium requests",
        "Premium requests: gross: 2 requests",
    ):
        assert expected in content
    assert "$" not in content and "USD" not in content and "misleading" not in content


def test_gross_is_total_of_two_colored_segments_not_three_added_values():
    totals = [
        MetricTotal(f"billing.amount.{kind}", "ignored", Decimal(value), "source_amount")
        for kind, value in (("gross", 100), ("discount", 70), ("net", 30))
    ]
    svg = render_card(stats(totals), capabilities(), username="alice")
    root = ET.fromstring(svg)
    segments = [node for node in root.iter() if node.get("data-kind")]
    assert {node.get("data-kind") for node in segments} == {"net", "discount"}
    assert sum(float(node.get("width")) for node in segments) == int(root.get("width")) - 56
    assert {node.get("data-value") for node in segments} == {"70", "30"}


def test_unreconciled_or_missing_net_has_no_inferred_segments():
    totals = [
        MetricTotal("billing.amount.gross", "ignored", Decimal(100), "source_amount"),
        MetricTotal("billing.amount.discount", "ignored", Decimal(20), "source_amount"),
    ]
    svg = render_card(stats(totals), capabilities(), username="alice")
    assert not any(node.get("data-kind") for node in ET.fromstring(svg).iter())
    assert "no derived segments shown" in svg


def test_units_are_rendered_separately() -> None:
    totals = [
        MetricTotal("billing.amount.net", "ignored", Decimal(2), unit)
        for unit in ("credits", "source_amount")
    ]
    content = text(render_card(stats(totals), capabilities(), username="alice"))
    assert "2 credits" in content and "2 source_amount" in content


def test_show_updated_false_and_unavailable_freshness() -> None:
    for model, show in [(stats(), False), (stats(last_updated_at=None), True)]:
        assert "Collected:" not in text(
            render_card(model, capabilities(), username="alice", show_updated_at=show)
        )


def test_dimensions_adapt_to_content_and_layout() -> None:
    dimensions = []
    for layout in ("compact", "default", "full"):
        root = ET.fromstring(render_card(stats(), capabilities(), username="alice", layout=layout))
        dimensions.append(int(root.attrib["height"]))
        last_y = max(int(node.attrib["y"]) for node in root.findall(".//svg:text", NS))
        assert last_y < int(root.attrib["height"])
    assert dimensions[0] < dimensions[1] < dimensions[2]
    short = ET.fromstring(render_card(stats(), capabilities(), username="alice"))
    long = ET.fromstring(render_card(stats(), capabilities(), username="W" * 200))
    assert int(long.attrib["width"]) > int(short.attrib["width"])


@pytest.mark.parametrize("kwargs", [{"theme": "unknown"}, {"layout": "unknown"}])
def test_unknown_theme_or_layout_rejected(kwargs) -> None:
    with pytest.raises(ValueError):
        render_card(stats(), capabilities(), username="alice", **kwargs)


def test_wrong_provider_and_invalid_capabilities_rejected() -> None:
    with pytest.raises(ValueError, match="another provider"):
        render_card(stats(provider_id=ProviderId.ORGANISATION), capabilities(), username="alice")
    with pytest.raises(ValueError, match="registered"):
        render_card(stats([]), capabilities(supported_metrics={"fake.requests"}), username="alice")


@pytest.mark.parametrize(
    "total",
    [
        MetricTotal("tokens.input", "ignored", Decimal(1), "requests"),
        MetricTotal("tokens.input", "ignored", Decimal("NaN"), "tokens"),
    ],
)
def test_invalid_prebuilt_total_rejected(total) -> None:
    with pytest.raises(ValueError):
        render_card(stats([total]), capabilities(), username="alice")


def test_presentation_config_and_compact_numbers_preserve_exact_description():
    config = CardConfig(
        theme="midnight", title="<Alice & Co>", footer="Custom <footer>", number_format="compact"
    )
    svg = render_card(
        stats([MetricTotal("tokens.input", "ignored", Decimal("12345.6789"), "tokens")]),
        capabilities(),
        username="alice",
        **config.model_dump(exclude={"sections"}),
        sections=config.sections,
    )
    assert "12.3K" in text(svg)
    assert "12345.6789 tokens" in text(svg)
    assert "<Alice & Co>" in text(svg) and "Custom <footer>" in text(svg)
    assert "Collected:" not in text(svg)
    assert ET.fromstring(svg).find("svg:rect", NS).get("fill") == "#15132b"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("191.47852670", "191.48"),
        ("1.925", "1.92"),
        ("1.935", "1.94"),
        ("0", "0.00"),
        ("193961", "193,961.00"),
        ("123456789012345678901234567890.125", "123,456,789,012,345,678,901,234,567,890.12"),
    ],
)
def test_rounded_numbers_preserve_exact_accessibility_values(value, expected):
    config = CardConfig(number_format="rounded")
    svg = render_card(
        stats([MetricTotal("tokens.input", "ignored", Decimal(value), "tokens")]),
        capabilities(),
        username="alice",
        **config.model_dump(exclude={"sections"}),
        sections=config.sections,
    )
    root = ET.fromstring(svg)
    assert expected in " ".join(node.text or "" for node in root.findall(".//svg:text", NS))
    assert f"{value} tokens" in root.find("svg:desc", NS).text


def test_rounded_billing_and_model_labels_keep_exact_segment_data():
    value = Decimal("1.914785148")
    totals = [
        MetricTotal(f"billing.amount.{kind}", "ignored", amount, "source_amount")
        for kind, amount in (("gross", value), ("discount", value), ("net", Decimal(0)))
    ]
    totals.append(MetricTotal("billing.ai_credits.gross_quantity", "ignored", value, "ai-credits"))
    svg = render_card(
        stats(
            totals,
            breakdowns=(
                DimensionTotal(
                    "model", "Example", "billing.ai_credits.gross_quantity", value, "ai-credits"
                ),
            ),
        ),
        capabilities(supported_dimensions={"model"}),
        username="alice",
        number_format="rounded",
    )
    root = ET.fromstring(svg)
    visible = " ".join(node.text or "" for node in root.findall(".//svg:text", NS))
    assert "Gross 1.91 reported amount" in visible
    assert "Discount 1.91" in visible and "Net 0.00" in visible
    assert "1.91 ai-credits" in visible
    assert "1.914785148" not in visible
    assert any(node.get("data-value") == "1.914785148" for node in root.iter())


def test_section_visibility_removes_metrics_from_accessibility_and_visuals():
    values = [
        MetricTotal("tokens.input", "ignored", Decimal(123), "tokens"),
        MetricTotal("billing.amount.gross", "ignored", Decimal(12), "source_amount"),
    ]
    svg = render_card(
        stats(values),
        capabilities(),
        username="alice",
        layout="full",
        sections=CardSectionsConfig(token_usage=False, billing=False),
    )
    assert "Tokens:" not in text(svg) and "Billing amount:" not in text(svg)
    assert "No data collected" in text(svg)


@pytest.mark.parametrize("layout,limit", [("compact", 0), ("default", 5), ("full", 10)])
def test_model_breakdowns_are_capability_gated_bounded_and_escaped(layout, limit):
    metric = "billing.ai_credits.gross_quantity"
    values = [MetricTotal(metric, "ignored", Decimal(66), "credits")]
    groups = tuple(
        DimensionTotal(metric, "credits", "model", f"<model {i}>", Decimal(i)) for i in range(12)
    )
    model = stats(values, breakdowns=groups)
    caps = capabilities(supported_dimensions={"model"})
    svg = render_card(model, caps, username="alice", layout=layout)
    content = text(svg)
    assert ("Models /" in content) == bool(limit)
    assert ("Additional entries omitted" in content) == bool(limit)
    for i in range(12):
        assert (f"<model {i}>" in content) == (i >= 12 - limit)
    hidden = render_card(model, caps, username="alice", sections=CardSectionsConfig(models=False))
    assert "<model" not in text(hidden)
    unsupported = render_card(model, capabilities(), username="alice")
    assert "<model" not in text(unsupported)


def test_unknown_number_format_rejected():
    with pytest.raises(ValueError, match="number format"):
        render_card(stats(), capabilities(), username="alice", number_format="unknown")


def test_organisation_language_section_preserves_supported_zero():
    metric = "org.code_generation_activity"
    caps = capabilities(
        provider_id=ProviderId.ORGANISATION,
        supported_metrics={metric},
        supported_dimensions={"language"},
        time_granularities={TimeGranularity.DAY},
    )
    model = stats(
        [MetricTotal(metric, "ignored", Decimal(0), "count")],
        provider_id=ProviderId.ORGANISATION,
        breakdowns=(DimensionTotal(metric, "count", "language", "Python & XML", Decimal(0)),),
    )
    svg = render_card(model, caps, username="alice")
    assert "Languages / Code generation activities" in text(svg)
    assert "Python & XML" in text(svg) and "0 count" in text(svg)
    hidden = render_card(
        model, caps, username="alice", sections=CardSectionsConfig(languages=False)
    )
    assert "Python & XML" not in text(hidden)


def test_opentelemetry_activity_visibility_is_independent_of_tokens():
    keys = {"otel.agent_sessions", "otel.tokens.input"}
    caps = capabilities(
        provider_id=ProviderId.OPENTELEMETRY,
        supported_metrics=keys,
        historical_backfill=False,
        collection_mode=CollectionMode.EVENT_DRIVEN,
        time_granularities={TimeGranularity.EVENT},
    )
    model = stats(
        [
            MetricTotal("otel.agent_sessions", "ignored", Decimal(2), "count"),
            MetricTotal("otel.tokens.input", "ignored", Decimal(100), "tokens"),
        ],
        provider_id=ProviderId.OPENTELEMETRY,
    )
    svg = render_card(
        model, caps, username="alice", sections=CardSectionsConfig(agent_activity=False)
    )
    assert "Agent sessions" not in text(svg)
    assert "Input tokens" in text(svg)
