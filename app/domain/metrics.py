from collections.abc import Iterable
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict, Field

from app.settings import ProviderId


class Aggregation(StrEnum):
    SUM = "sum"
    LAST = "last"
    RATIO = "ratio"


class MetricDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    description: str = Field(min_length=1)
    # None means the source supplies the unit; it never implies a currency.
    unit: str | None
    provider_ids: frozenset[ProviderId] = Field(min_length=1)
    aggregation: Aggregation = Aggregation.SUM
    additive: bool = True
    is_ratio: bool = False

    def format_value(self, value: Decimal) -> str:
        return format(value, "f")


class MetricRegistry:
    def __init__(self, definitions: Iterable[MetricDefinition]) -> None:
        metrics: dict[str, MetricDefinition] = {}
        for definition in definitions:
            if definition.key in metrics:
                raise ValueError("Duplicate metric definition")
            if definition.is_ratio != (definition.aggregation == Aggregation.RATIO):
                raise ValueError("Ratio metrics require ratio aggregation")
            if definition.additive and definition.aggregation != Aggregation.SUM:
                raise ValueError("Only sum metrics may be additive")
            metrics[definition.key] = definition
        self.definitions = MappingProxyType(metrics)

    def get(self, key: str, provider_id: ProviderId) -> MetricDefinition:
        definition = self.definitions.get(key)
        if definition is None or provider_id not in definition.provider_ids:
            raise ValueError("Metric is not registered for this provider")
        return definition


# These are internal definitions, not a promise of endpoint/account availability.
# Organization and OTel mappings are added only with verified adapter fixtures.
METRIC_REGISTRY = MetricRegistry(
    [
        MetricDefinition(
            key=f"billing.ai_credits.{kind}_quantity",
            label=f"AI credits: {kind}",
            description=f"Source-reported {kind} AI credit quantity, not a request count.",
            unit=None,
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
        for kind in ("gross", "discount", "net")
    ]
    + [
        MetricDefinition(
            key=f"billing.amount.{kind}",
            label=f"Billing amount: {kind}",
            description=f"Source-reported {kind} amount in the source currency.",
            unit=None,
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
        for kind in ("gross", "discount", "net")
    ]
    + [
        MetricDefinition(
            key=f"tokens.{kind}",
            label=f"Tokens: {kind.replace('_', ' ')}",
            description=f"Source-reported {kind} tokens; never interpreted as requests.",
            unit="tokens",
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
        for kind in ("input", "output", "image_input", "image_output", "cache_read", "cache_write")
    ]
    + [
        MetricDefinition(
            key="billing.premium_requests.quantity",
            label="Premium request quantity",
            description="Gross quantity explicitly reported by the premium request endpoint.",
            unit=None,
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
    ]
    + [
        MetricDefinition(
            key=f"billing.premium_requests.{kind}_quantity",
            label=f"Premium requests: {kind}",
            description=f"Source-reported {kind} premium request quantity.",
            unit=None,
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
        for kind in ("discount", "net")
    ]
    + [
        MetricDefinition(
            key=f"billing.{report}.amount.{kind}",
            label=f"{report.replace('_', ' ').title()} amount: {kind}",
            description=f"Source-reported {kind} {report} amount; not additive with AI credits.",
            unit=None,
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
        for report in ("premium_requests", "usage")
        for kind in ("gross", "discount", "net")
    ]
    + [
        MetricDefinition(
            key="billing.usage.quantity",
            label="Copilot billing usage quantity",
            description="Copilot quantity from total billing; not additive with other reports.",
            unit=None,
            provider_ids=frozenset({ProviderId.PERSONAL_BILLING}),
        )
    ]
    + [
        MetricDefinition(
            key=key,
            label=label,
            description=f"Source-reported per-user {label.lower()}, isolated from billing reports.",
            unit=unit,
            provider_ids=frozenset({ProviderId.ORGANISATION}),
        )
        for key, label, unit in (
            ("org.ai_credits.used", "AI credits used", "credits"),
            ("org.user_initiated_interactions", "User interactions", "count"),
            ("org.code_generation_activity", "Code generation activities", "count"),
            ("org.code_acceptance_activity", "Code acceptance activities", "count"),
            ("org.loc.added", "Lines added", "lines"),
            ("org.loc.deleted", "Lines deleted", "lines"),
            ("org.loc.suggested_added", "Lines suggested to add", "lines"),
            ("org.loc.suggested_deleted", "Lines suggested to delete", "lines"),
            ("org.pull_requests.created", "Pull requests created", "count"),
            ("org.pull_requests.merged", "Pull requests merged", "count"),
            ("org.pull_requests.reviewed", "Pull requests reviewed", "count"),
            ("org.cli.requests", "CLI requests", "count"),
            ("org.cli.sessions", "CLI sessions", "count"),
            ("org.cli.tokens.input", "CLI input tokens", "tokens"),
            ("org.cli.tokens.output", "CLI output tokens", "tokens"),
            ("org.vscode_agent.sessions", "VS Code agent sessions", "count"),
            ("org.vscode_agent.user_messages", "VS Code agent user messages", "count"),
        )
    ]
    + [
        MetricDefinition(
            key=key,
            label=label,
            description="Telemetry event reported by a connected IDE or agent.",
            unit=unit,
            provider_ids=frozenset({ProviderId.OPENTELEMETRY}),
        )
        for key, label, unit in (
            ("otel.model_requests", "Model requests", "requests"),
            ("otel.tokens.input", "Input tokens", "tokens"),
            ("otel.tokens.output", "Output tokens", "tokens"),
            ("otel.chat_messages", "Chat messages", "count"),
            ("otel.agent_sessions", "Agent sessions", "count"),
        )
    ]
)
