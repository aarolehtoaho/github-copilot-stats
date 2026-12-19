"""Small deterministic SVG renderer shared by future API surfaces."""

from dataclasses import dataclass
from unicodedata import east_asian_width

from jinja2 import Environment, StrictUndefined

from app.domain.aggregation import AggregatedStats
from app.domain.metrics import METRIC_REGISTRY
from app.providers.capabilities import ProviderCapabilities

_TEMPLATE = Environment(autoescape=True, undefined=StrictUndefined).from_string("""\
<svg xmlns="http://www.w3.org/2000/svg" width="{{ width }}" height="{{ height }}"
     viewBox="0 0 {{ width }} {{ height }}" role="img" aria-labelledby="card-title card-desc">
  <title id="card-title">{{ username }} - {{ provider_name }}</title>
  <desc id="card-desc">{{ description }}</desc>
  <rect x="0.5" y="0.5" width="{{ width - 1 }}" height="{{ height - 1 }}" rx="12"
        fill="{{ palette.background }}" stroke="{{ palette.border }}"/>
  <rect x="24" y="16" width="40" height="3" rx="1" fill="{{ palette.accent }}"/>
  <g font-family="DejaVu Sans Mono, monospace" fill="{{ palette.text }}">
{% for line in lines %}
    <text x="24" y="{{ line.y }}" font-size="{{ line.size }}"
          font-weight="{{ 600 if line.heading else 400 }}"
          fill="{{ palette.accent if line.heading else palette.text }}">{{ line.text }}</text>
{% endfor %}
  </g>
</svg>
""")

_THEMES = {
    "dark": {"background": "#101820", "border": "#31404e", "text": "#e6edf3", "accent": "#79c0ff"},
    "light": {"background": "#ffffff", "border": "#d0d7de", "text": "#24292f", "accent": "#0969da"},
}

_GROUP_ORDER = (
    "AI Credits",
    "Billing Amounts (AI Credit Report)",
    "Tokens",
    "Premium Requests",
    "Billing Amounts (Premium Request Report)",
    "Copilot Billing Usage (Total Usage Report)",
)


@dataclass(frozen=True)
class _Line:
    text: str
    y: int
    size: int
    heading: bool = False


def _group(key: str) -> str:
    if key.startswith("billing.ai_credits."):
        return "AI Credits"
    if key.startswith("billing.amount."):
        return "Billing Amounts (AI Credit Report)"
    if key.startswith("tokens."):
        return "Tokens"
    if key.startswith("billing.premium_requests.amount."):
        return "Billing Amounts (Premium Request Report)"
    if key.startswith("billing.premium_requests."):
        return "Premium Requests"
    return "Copilot Billing Usage (Total Usage Report)"


def _xml_text(value: str) -> str:
    # XML 1.0 forbids control characters even when HTML/XML escaping is enabled.
    return (
        "".join(
            character
            for character in value
            if character in "\t\n\r"
            or 0x20 <= ord(character) <= 0xD7FF
            or 0xE000 <= ord(character) <= 0xFFFD
            or 0x10000 <= ord(character) <= 0x10FFFF
        )
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("\t", " ")
    )


def render_card(
    stats: AggregatedStats,
    capabilities: ProviderCapabilities,
    *,
    username: str,
    theme: str = "dark",
    layout: str = "default",
    show_updated_at: bool = True,
) -> str:
    """Render only registered, declared totals; no unsupported placeholder sections.

    All layouts retain every supported total. Compact minimizes spacing, default
    separates metric families, and full additionally displays retained time bounds.
    No external resources, links, raw markup or clock-dependent content are emitted.
    """
    capabilities.validate_metrics()
    if stats.provider_id != capabilities.provider_id:
        raise ValueError("Stats belong to another provider")
    if theme not in _THEMES:
        raise ValueError("Unknown card theme")
    if layout not in {"compact", "default", "full"}:
        raise ValueError("Unknown card layout")

    lines: list[_Line] = []
    y = 0
    spacing = 22 if layout == "compact" else 28

    def add(text: str, *, heading: bool = False, size: int = 14) -> None:
        nonlocal y
        y += spacing
        lines.append(_Line(_xml_text(text), y + 12, size, heading))

    add(username, heading=True, size=18)
    add(capabilities.display_name, size=13)
    groups: dict[str, list[tuple[int, str, str]]] = {}
    for total in sorted(stats.totals, key=lambda total: (total.metric_key, total.unit)):
        if total.metric_key not in capabilities.supported_metrics:
            continue
        definition = METRIC_REGISTRY.get(total.metric_key, stats.provider_id)
        if definition.unit is not None and total.unit != definition.unit:
            raise ValueError("Total unit does not match metric definition")
        if not total.value.is_finite():
            raise ValueError("Total must be finite")
        # Canonical labels prevent callers from mislabelling gross/discount/net totals.
        label = definition.label
        if total.metric_key == "billing.premium_requests.quantity":
            label = "Premium requests: gross"
        kind = total.metric_key.rsplit(".", 1)[-1].removesuffix("_quantity")
        rank = {"gross": 0, "discount": 1, "net": 2, "quantity": 0}.get(kind, 3)
        groups.setdefault(_group(total.metric_key), []).append(
            (rank, total.metric_key, f"{label}: {format(total.value, 'f')} {total.unit}")
        )
    for heading in _GROUP_ORDER:
        if heading not in groups:
            continue
        entries = groups[heading]
        if layout != "compact":
            y += 8
        add(heading, heading=True, size=13)
        for _, _, entry in sorted(entries):
            add(entry)
    if not groups:
        add("No data collected")
    if layout == "full" and groups:
        if stats.period_start is not None and stats.period_end is not None:
            add(
                f"Data period: {stats.period_start.isoformat()} to {stats.period_end.isoformat()}",
                size=12,
            )
        if stats.first_data_at is not None:
            add(f"First data: {stats.first_data_at.isoformat()}", size=12)
    if show_updated_at and groups and stats.last_updated_at is not None:
        add(f"Collected: {stats.last_updated_at.isoformat()}", size=12)

    width = max(
        440 if layout == "compact" else 640,
        int(
            max(
                sum(1.05 if east_asian_width(char) in {"W", "F"} else 0.65 for char in line.text)
                * line.size
                for line in lines
            )
        )
        + 48,
    )
    height = y + 36
    description = "; ".join(line.text for line in lines)
    return _TEMPLATE.render(
        width=width,
        height=height,
        username=_xml_text(username),
        provider_name=_xml_text(capabilities.display_name),
        description=description,
        palette=_THEMES[theme],
        lines=lines,
    )
