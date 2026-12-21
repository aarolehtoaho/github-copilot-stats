"""Deterministic visual cards over provider-scoped, retained observations."""

from datetime import timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from math import ceil

from jinja2 import Environment, StrictUndefined

from app.config.schema import CardSectionsConfig
from app.domain.aggregation import AggregatedStats, _exact_sum
from app.domain.metrics import METRIC_REGISTRY
from app.providers.capabilities import ProviderCapabilities, TimeGranularity
from app.settings import ProviderId

_THEMES = {
    "dark": {
        "background": "#101820",
        "panel": "#192430",
        "border": "#31404e",
        "text": "#e6edf3",
        "muted": "#96a9bc",
        "grid": "#293847",
    },
    "light": {
        "background": "#ffffff",
        "panel": "#f3f6fb",
        "border": "#d0d7de",
        "text": "#24292f",
        "muted": "#64748b",
        "grid": "#dce4ee",
    },
    "midnight": {
        "background": "#15132b",
        "panel": "#211e3c",
        "border": "#454064",
        "text": "#f1efff",
        "muted": "#b6b0d2",
        "grid": "#34304f",
    },
}
_INPUT, _OUTPUT, _DISCOUNT, _NET = "#3b82f6", "#059669", "#8b5cf6", "#d97706"
_TEMPLATE = Environment(autoescape=True, undefined=StrictUndefined).from_string("""\
<svg xmlns="http://www.w3.org/2000/svg" width="{{ width }}" height="{{ height }}"
     viewBox="0 0 {{ width }} {{ height }}" role="img" aria-labelledby="card-title card-desc">
<title id="card-title">{{ username }} - {{ provider_name }}</title>
<desc id="card-desc">{{ description }}</desc>
<rect x="0.5" y="0.5" width="{{ width - 1 }}" height="{{ height - 1 }}" rx="18"
      fill="{{ palette.background }}" stroke="{{ palette.border }}"/>
<g font-family="Noto Sans, sans-serif" fill="{{ palette.text }}">
  <rect x="28" y="24" width="30" height="4" rx="2" fill="{{ input_color }}"/>
  <text x="{{ width - 28 }}" y="29" text-anchor="end" font-size="10"
        fill="{{ palette.muted }}">{{ status }}</text>
   <text x="28" y="57" font-size="21" font-weight="700">{{ heading }}</text>
  <text x="28" y="80" font-size="12" fill="{{ palette.muted }}">
    {{ provider_name }} / {{ coverage }}</text>
{% for tile in tiles %}
  <rect x="{{ tile.x }}" y="104" width="{{ tile.width }}" height="76" rx="10"
        fill="{{ palette.panel }}"/>
  <text x="{{ tile.x + 14 }}" y="128" font-size="11" fill="{{ palette.muted }}">
    {{ tile.label }}</text>
  <text x="{{ tile.x + 14 }}" y="158" font-size="{{ tile.size }}"
        font-weight="700">{{ tile.value }}</text>
{% endfor %}
{% for bar in breakdowns %}
  <text x="28" y="{{ bar.y }}" font-size="13" font-weight="600">{{ bar.label }}</text>
  <text x="{{ width - 28 }}" y="{{ bar.y }}" text-anchor="end" font-size="12"
        fill="{{ palette.muted }}">Gross {{ bar.gross }} {{ bar.unit }}</text>
  <rect x="28" y="{{ bar.y + 12 }}" width="{{ plot_width }}" height="16" rx="5"
        fill="{{ palette.grid }}"/>
{% if bar.reconciled %}
  <rect x="28" y="{{ bar.y + 12 }}" width="{{ bar.discount_width }}" height="16" rx="4"
        fill="{{ discount_color }}" data-kind="discount" data-value="{{ bar.discount_raw }}">
    <title>{{ bar.label }} discount: {{ bar.discount }} {{ bar.unit }}</title></rect>
  <rect x="{{ 28 + bar.discount_width }}" y="{{ bar.y + 12 }}" width="{{ bar.net_width }}"
        height="16" rx="4" fill="{{ net_color }}" data-kind="net" data-value="{{ bar.net_raw }}">
    <title>{{ bar.label }} net: {{ bar.net }} {{ bar.unit }}</title></rect>
{% endif %}
  <circle cx="33" cy="{{ bar.y + 45 }}" r="4" fill="{{ discount_color }}"/>
  <text x="44" y="{{ bar.y + 49 }}" font-size="11" fill="{{ palette.muted }}">
    Discount {{ bar.discount }}</text>
  <circle cx="{{ width / 2 }}" cy="{{ bar.y + 45 }}" r="4" fill="{{ net_color }}"/>
  <text x="{{ width / 2 + 11 }}" y="{{ bar.y + 49 }}" font-size="11"
        fill="{{ palette.muted }}">Net {{ bar.net }}</text>
{% if not bar.reconciled %}
  <text x="28" y="{{ bar.y + 66 }}" font-size="10" fill="{{ palette.muted }}">{{ bar.note }}</text>
{% endif %}
{% endfor %}
{% if chart %}
  <text x="28" y="{{ chart.y }}" font-size="14" font-weight="600">{{ chart.title }}</text>
{% for legend in chart.legends %}
  <circle cx="{{ legend.x }}" cy="{{ chart.y + 22 }}" r="4" fill="{{ legend.color }}"/>
  <text x="{{ legend.x + 11 }}" y="{{ chart.y + 26 }}" font-size="11"
        fill="{{ palette.muted }}">{{ legend.label }}</text>
{% endfor %}
{% for tick in chart.ticks %}
  <line x1="60" y1="{{ tick.y }}" x2="{{ width - 28 }}" y2="{{ tick.y }}"
        stroke="{{ palette.grid }}"/>
  <text x="50" y="{{ tick.y + 4 }}" text-anchor="end" font-size="10"
        fill="{{ palette.muted }}">{{ tick.label }}</text>
{% endfor %}
{% for point in chart.bars %}
  <rect x="{{ point.x }}" y="{{ point.y }}" width="{{ point.width }}"
        height="{{ point.height }}" rx="2" fill="{{ point.color }}"
        data-metric="{{ point.metric }}" data-period="{{ point.period }}"
        data-value="{{ point.raw }}"><title>{{ point.title }}</title></rect>
{% endfor %}
{% for label in chart.labels %}
  <text x="{{ label.x }}" y="{{ chart.bottom + 19 }}" text-anchor="middle" font-size="10"
        fill="{{ palette.muted }}">{{ label.text }}</text>
{% endfor %}
  <text x="60" y="{{ chart.bottom + 40 }}" font-size="10" fill="{{ palette.muted }}">
    Missing periods are gaps, not zero usage.</text>
{% endif %}
{% for row in comparisons %}
  <text x="28" y="{{ row.y }}" font-size="11" fill="{{ palette.muted }}">{{ row.label }}</text>
{% if not row.get('heading', false) %}
  <rect x="28" y="{{ row.y + 9 }}" width="{{ plot_width }}" height="8" rx="4"
        fill="{{ palette.grid }}"/>
  <rect x="28" y="{{ row.y + 9 }}" width="{{ row.width }}" height="8" rx="4"
        fill="{{ input_color }}"/>
  <text x="{{ width - 28 }}" y="{{ row.y }}" text-anchor="end" font-size="11">
    {{ row.value }} {{ row.unit }}</text>
{% endif %}
{% endfor %}
{% for line in details %}
  <text x="28" y="{{ line.y }}" font-size="11" fill="{{ palette.muted }}">{{ line.text }}</text>
{% endfor %}
  <line x1="28" y1="{{ height - 43 }}" x2="{{ width - 28 }}" y2="{{ height - 43 }}"
        stroke="{{ palette.border }}"/>
  <text x="28" y="{{ height - 22 }}" font-size="10" fill="{{ palette.muted }}">{{ footer }}</text>
</g></svg>
""")


def _xml_text(value: str) -> str:
    return (
        "".join(
            char
            for char in value
            if char in "\t\n\r"
            or 0x20 <= ord(char) <= 0xD7FF
            or 0xE000 <= ord(char) <= 0xFFFD
            or 0x10000 <= ord(char) <= 0x10FFFF
        )
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("\t", " ")
    )


def _number(value: Decimal) -> str:
    integer, dot, fraction = format(value, "f").partition(".")
    sign = "-" if integer.startswith("-") else ""
    integer = integer.removeprefix("-")
    groups = [integer[max(0, end - 3) : end] for end in range(len(integer), 0, -3)]
    return sign + ",".join(reversed(groups)) + (dot + fraction if dot else "")


def _ratio(value: Decimal, maximum: Decimal) -> float:
    with localcontext() as context:
        context.prec = 50
        return float(max(Decimal(0), min(Decimal(1), value / maximum))) if maximum > 0 else 0.0


def _rounded_number(value: Decimal) -> str:
    with localcontext() as context:
        context.rounding = ROUND_HALF_EVEN
        return format(value, ",.2f")


def _axis_label(value: Decimal) -> str:
    for scale, suffix in (
        (Decimal("1e12"), "T"),
        (Decimal("1e9"), "B"),
        (Decimal("1e6"), "M"),
        (Decimal("1e3"), "K"),
    ):
        if value >= scale:
            with localcontext() as context:
                context.prec = 50
                return format(value / scale, ".1f").rstrip("0").rstrip(".") + suffix
    return _number(value)


def render_card(
    stats: AggregatedStats,
    capabilities: ProviderCapabilities,
    *,
    username: str,
    theme: str = "dark",
    layout: str = "default",
    show_updated_at: bool = True,
    partial: bool = False,
    stale: bool = False,
    sections: CardSectionsConfig | None = None,
    title: str | None = None,
    footer: str | None = None,
    number_format: str = "exact",
) -> str:
    capabilities.validate_metrics()
    if stats.provider_id != capabilities.provider_id:
        raise ValueError("Stats belong to another provider")
    if theme not in _THEMES or layout not in {"compact", "default", "full"}:
        raise ValueError("Unknown card theme or layout")
    if number_format not in {"exact", "compact", "rounded"}:
        raise ValueError("Unknown number format")
    sections = sections or CardSectionsConfig()
    heading = _xml_text(title if title is not None else username)
    width = max({"compact": 540, "default": 760, "full": 820}[layout], len(heading) * 21 + 56)
    display_number = {
        "exact": _number,
        "compact": _axis_label,
        "rounded": _rounded_number,
    }[number_format]
    detail_number = _rounded_number if number_format == "rounded" else _number
    plot_width = width - 56
    totals = {}
    descriptions = []
    for total in sorted(stats.totals, key=lambda item: (item.metric_key, item.unit)):
        if total.metric_key not in capabilities.supported_metrics:
            continue
        if (
            (not sections.billing and total.metric_key.startswith("billing."))
            or (not sections.token_usage and "tokens." in total.metric_key)
            or (
                not sections.agent_activity
                and total.metric_key.startswith("otel.")
                and "tokens." not in total.metric_key
            )
            or (not sections.agent_activity and total.metric_key.startswith("org.vscode_agent."))
        ):
            continue
        definition = METRIC_REGISTRY.get(total.metric_key, stats.provider_id)
        if definition.unit is not None and definition.unit != total.unit:
            raise ValueError("Total unit does not match metric definition")
        if not total.value.is_finite():
            raise ValueError("Total must be finite")
        totals[total.metric_key, total.unit] = total
        label = (
            "Premium requests: gross"
            if total.metric_key == "billing.premium_requests.quantity"
            else definition.label
        )
        descriptions.append(f"{label}: {format(total.value, 'f')} {total.unit}")
    otel = stats.provider_id == ProviderId.OPENTELEMETRY
    billing = stats.provider_id == ProviderId.PERSONAL_BILLING
    if otel:
        input_key = "otel.tokens.input"
        output_key = "otel.tokens.output"
    elif billing:
        input_key = "tokens.input"
        output_key = "tokens.output"
    else:
        input_key = "org.cli.tokens.input"
        output_key = "org.cli.tokens.output"
    hero_keys = (
        ["billing.ai_credits.gross_quantity", input_key, output_key]
        if billing
        else (
            ["otel.model_requests", input_key, output_key]
            if otel
            else [
                "org.user_initiated_interactions",
                "org.code_generation_activity",
                "org.ai_credits.used",
            ]
        )
    )
    heroes = [total for key in hero_keys for (metric, _), total in totals.items() if metric == key][
        :3
    ]
    if not heroes:
        heroes = list(totals.values())[:3]
    tile_width = (plot_width - max(0, len(heroes) - 1) * 12) / max(1, len(heroes))
    hero_labels = {
        "billing.ai_credits.gross_quantity": "Gross credits",
        input_key: "Input tokens",
        output_key: "Output tokens",
        "org.user_initiated_interactions": "Interactions",
        "org.code_generation_activity": "Code generations",
        "org.ai_credits.used": "AI credits",
    }
    tiles = [
        {
            "x": 28 + index * (tile_width + 12),
            "width": tile_width,
            "label": hero_labels.get(
                total.metric_key,
                _xml_text(METRIC_REGISTRY.get(total.metric_key, stats.provider_id).label),
            ),
            "value": display_number(total.value),
            "size": max(
                10, min(23, int((tile_width - 28) / max(1, len(display_number(total.value))) / 0.7))
            ),
        }
        for index, total in enumerate(heroes)
    ]
    y = (198 if layout == "compact" else 214) if tiles else (106 if layout == "compact" else 118)
    breakdowns = []
    if not otel:
        families = (
            (
                "AI credits",
                "billing.ai_credits.gross_quantity",
                "billing.ai_credits.discount_quantity",
                "billing.ai_credits.net_quantity",
            ),
            (
                "AI credit billing",
                "billing.amount.gross",
                "billing.amount.discount",
                "billing.amount.net",
            ),
            (
                "Premium requests",
                "billing.premium_requests.quantity",
                "billing.premium_requests.discount_quantity",
                "billing.premium_requests.net_quantity",
            ),
            (
                "Premium request billing",
                "billing.premium_requests.amount.gross",
                "billing.premium_requests.amount.discount",
                "billing.premium_requests.amount.net",
            ),
            (
                "Copilot total usage billing",
                "billing.usage.amount.gross",
                "billing.usage.amount.discount",
                "billing.usage.amount.net",
            ),
        )
        for label, gross_key, discount_key, net_key in families:
            if layout != "full" and gross_key == "billing.premium_requests.amount.gross":
                continue
            for (metric, unit), gross in totals.items():
                if metric != gross_key:
                    continue
                discount, net = totals.get((discount_key, unit)), totals.get((net_key, unit))
                reconciled = bool(
                    discount is not None
                    and net is not None
                    and min(gross.value, discount.value, net.value) >= 0
                    and _exact_sum((discount.value, net.value)) == gross.value
                )
                breakdowns.append(
                    {
                        "label": label,
                        "y": y,
                        "unit": "reported amount" if unit == "source_amount" else _xml_text(unit),
                        "gross": detail_number(gross.value),
                        "discount": detail_number(discount.value) if discount else "not reported",
                        "net": detail_number(net.value) if net else "not reported",
                        "reconciled": reconciled,
                        "discount_width": round(plot_width * _ratio(discount.value, gross.value), 3)
                        if reconciled and discount is not None
                        else 0,
                        "net_width": round(plot_width * _ratio(net.value, gross.value), 3)
                        if reconciled and net is not None
                        else 0,
                        "discount_raw": format(discount.value, "f") if discount else "",
                        "net_raw": format(net.value, "f") if net else "",
                        "note": "Missing or unreconciled values; no derived segments shown.",
                    }
                )
                y += 82 if reconciled else 98
    chart = None
    selected_series = [
        series
        for series in stats.series
        if series.metric_key in {input_key, output_key}
        and series.metric_key in capabilities.supported_metrics
        and (series.metric_key, series.unit) in totals
        and series.unit == "tokens"
    ]
    if selected_series:
        periods = sorted(
            {point.period_start for series in selected_series for point in series.points}
        )
        values = {
            (series.metric_key, point.period_start): point.value
            for series in selected_series
            for point in series.points
        }
        maximum = max(
            (value for value in values.values() if value is not None and value >= 0),
            default=Decimal(0),
        )
        chart_top, chart_height = y + 46, 116 if layout == "compact" else 150
        bottom = chart_top + chart_height
        chart_width = width - 88
        slot = chart_width / max(1, len(periods))
        bar_width = min(22, slot / (len(selected_series) + 1))
        bars, legends, labels = [], [], []
        for index, series in enumerate(selected_series):
            color, label = (
                (_INPUT, "Input tokens")
                if series.metric_key == input_key
                else (_OUTPUT, "Output tokens")
            )
            legends.append({"x": 33 + index * 150, "label": label, "color": color})
            for position, period in enumerate(periods):
                value = values.get((series.metric_key, period))
                if value is None:
                    continue
                if not value.is_finite() or value < 0:
                    raise ValueError("Token history must contain finite nonnegative values")
                height = round(chart_height * _ratio(value, maximum), 3)
                bars.append(
                    {
                        "x": round(
                            60
                            + slot * (position + 0.5)
                            + (index - len(selected_series) / 2) * bar_width,
                            3,
                        ),
                        "y": bottom - height,
                        "width": max(0.5, bar_width - 2),
                        "height": height,
                        "color": color,
                        "metric": series.metric_key,
                        "period": period.isoformat(),
                        "raw": format(value, "f"),
                        "title": f"{label}, {period.date()}: {_number(value)}",
                    }
                )
        step = max(1, ceil(len(periods) / 6))
        monthly = TimeGranularity.MONTH in capabilities.time_granularities
        for index, period in enumerate(periods):
            if index % step == 0 or index == len(periods) - 1:
                labels.append(
                    {
                        "x": round(60 + slot * (index + 0.5), 3),
                        "text": period.strftime("%b %y" if monthly else "%d %b"),
                    }
                )
        ticks = [
            {
                "y": bottom - chart_height * fraction,
                "label": _axis_label(maximum * Decimal(str(fraction))),
            }
            for fraction in (0, 0.5, 1)
        ]
        chart = {
            "y": y,
            "title": "Token history / monthly" if monthly else "Token history / daily",
            "legends": legends,
            "bars": bars,
            "labels": labels,
            "ticks": ticks,
            "bottom": bottom,
        }
        y = bottom + 74
    comparisons = []
    if not billing:
        comparison_keys = {
            "org.user_initiated_interactions",
            "org.code_generation_activity",
            "org.code_acceptance_activity",
            "org.cli.requests",
            "org.vscode_agent.sessions",
            "otel.chat_messages",
            "otel.agent_sessions",
        }
        comparison_totals = [
            total for (metric, _), total in totals.items() if metric in comparison_keys
        ]
        for total in comparison_totals:
            maximum = max(
                (item.value for item in comparison_totals if item.unit == total.unit),
                default=Decimal(0),
            )
            comparisons.append(
                {
                    "y": y,
                    "label": _xml_text(
                        METRIC_REGISTRY.get(total.metric_key, stats.provider_id).label
                    ),
                    "value": detail_number(total.value),
                    "unit": _xml_text(total.unit),
                    "width": round(plot_width * _ratio(total.value, maximum), 3),
                }
            )
            y += 44
    dimension_metrics = {
        "model": "billing.ai_credits.gross_quantity"
        if billing
        else "otel.model_requests"
        if otel
        else "org.user_initiated_interactions",
        "language": "org.code_generation_activity",
    }
    for dimension, metric in dimension_metrics.items():
        if layout == "compact" or not getattr(sections, f"{dimension}s"):
            continue
        groups = [
            item
            for item in stats.breakdowns
            if item.dimension == dimension
            and item.metric_key == metric
            and dimension in capabilities.supported_dimensions
            and (item.metric_key, item.unit) in totals
        ]
        for unit in sorted({item.unit for item in groups}):
            items = sorted(
                (item for item in groups if item.unit == unit),
                key=lambda item: (-item.value, item.label),
            )
            if not items:
                continue
            details_label = (
                f"{dimension.title()}s / {METRIC_REGISTRY.get(metric, stats.provider_id).label}"
            )
            comparisons.append({"y": y, "label": details_label, "heading": True})
            y += 44
            for item in items[: 5 if layout == "default" else 10]:
                if not item.value.is_finite() or item.value < 0:
                    raise ValueError("Breakdown values must be finite and nonnegative")
                comparisons.append(
                    {
                        "y": y,
                        "label": _xml_text(item.label[:48]),
                        "value": display_number(item.value),
                        "unit": _xml_text(unit),
                        "width": round(plot_width * _ratio(item.value, items[0].value), 3),
                    }
                )
                descriptions.append(f"{dimension}: {item.label}: {_number(item.value)} {unit}")
                y += 44
            if len(items) > (5 if layout == "default" else 10):
                comparisons.append(
                    {
                        "y": y,
                        "label": "Additional entries omitted",
                        "value": "",
                        "unit": "",
                        "width": 0,
                        "heading": True,
                    }
                )
                y += 44
    details = []
    if not totals and not chart:
        details.append({"y": y, "text": "No data collected"})
        y += 26
    if layout == "full" and (totals or chart):
        for text in descriptions:
            details.append({"y": y, "text": _xml_text(text)})
            y += 19
        if stats.period_start is not None and stats.period_end is not None:
            details.append(
                {
                    "y": y,
                    "text": (
                        f"Data period: {stats.period_start.isoformat()} to "
                        f"{stats.period_end.isoformat()}"
                    ),
                }
            )
            y += 22
        if stats.first_data_at is not None:
            details.append({"y": y, "text": f"First data: {stats.first_data_at.isoformat()}"})
            y += 22
        if stats.first_collected_at is not None:
            details.append(
                {
                    "y": y,
                    "text": f"First collected: {stats.first_collected_at.isoformat()}",
                }
            )
            y += 22
        if stats.last_collected_at is not None:
            details.append(
                {"y": y, "text": f"Last collected: {stats.last_collected_at.isoformat()}"}
            )
            y += 22
    coverage = "No retained reporting periods"
    if (totals or chart) and stats.period_start is not None and stats.period_end is not None:
        interval = bool(
            capabilities.time_granularities & {TimeGranularity.MONTH, TimeGranularity.DAY}
        )
        last_period = (
            stats.period_end - timedelta(microseconds=1)
            if interval and stats.period_end > stats.period_start
            else stats.period_end
        )
        coverage = (
            f"{stats.period_start:%b %Y} - {last_period:%b %Y}"
            if billing
            else f"{stats.period_start:%d %b %Y} - {last_period:%d %b %Y}"
        )
    footer = (
        _xml_text(footer)
        if footer is not None
        else (
            f"Collected: {stats.last_updated_at.isoformat()}"
            if show_updated_at and (totals or chart) and stats.last_updated_at is not None
            else "Retained provider history / missing data is not zero"
        )
    )
    description = _xml_text(
        "; ".join(
            [*descriptions, coverage, *[bar["note"] for bar in breakdowns if not bar["reconciled"]]]
        )
    )
    return _TEMPLATE.render(
        width=width,
        height=int(y + 62),
        username=_xml_text(username),
        heading=heading,
        provider_name=_xml_text(capabilities.display_name),
        palette=_THEMES[theme],
        description=description,
        coverage=coverage,
        tiles=tiles,
        breakdowns=breakdowns,
        chart=chart,
        comparisons=comparisons,
        details=details,
        footer=footer,
        plot_width=plot_width,
        input_color=_INPUT,
        discount_color=_DISCOUNT,
        net_color=_NET,
        status="PARTIAL / STALE"
        if partial and stale
        else "PARTIAL DATA"
        if partial
        else "STALE DATA"
        if stale
        else "RETAINED HISTORY"
        if totals or chart
        else "NO DATA",
    )
