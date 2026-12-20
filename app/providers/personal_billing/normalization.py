"""Normalize official billing reports without retaining their raw payloads."""

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal, DecimalException, localcontext

from pydantic import ValidationError

from app.domain.observations import MetricObservation
from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.personal_billing.schemas import (
    AiCreditReport,
    PremiumRequestReport,
    UsageReport,
)
from app.settings import ProviderId

REPORT_SCHEMAS = {
    "ai_credit": AiCreditReport,
    "premium_request": PremiumRequestReport,
    "usage": UsageReport,
}
TOKEN_METRICS = {
    "tokenInput": "tokens.input",
    "tokenOutput": "tokens.output",
    "tokenImageInput": "tokens.image_input",
    "tokenImageOutput": "tokens.image_output",
    "tokenCacheRead": "tokens.cache_read",
    "tokenCacheWrite": "tokens.cache_write",
}


def normalize_report(
    payload: dict,
    *,
    username: str,
    report_type: str,
    year: int,
    month: int,
    observed_at: datetime,
) -> list[MetricObservation]:
    """Return exact monthly totals, ignoring unknown source fields.

    A response without a month cannot independently confirm monthly scope. In
    that case the requested month is authoritative; this is not evidence that
    the source explicitly reported a monthly filter. Day-filtered responses
    are never accepted as monthly totals. Fixtures are not captured reports.
    """
    try:
        if (
            not isinstance(payload, dict)
            or not isinstance(username, str)
            or not username
            or type(year) is not int
            or type(month) is not int
            or not isinstance(report_type, str)
            or report_type not in REPORT_SCHEMAS
        ):
            raise ValueError("Unsupported report or request scope")
        period_start = datetime(year, month, 1, tzinfo=UTC)
        period_end = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=UTC)
        report = REPORT_SCHEMAS[report_type].model_validate(payload)
        if report.timePeriod is not None:
            period = report.timePeriod
            if (
                period.year != year
                or (period.month is not None and period.month != month)
                or "day" in period.model_fields_set
            ):
                raise ValueError("Response period does not match monthly request")
        if report.user is not None and report.user.casefold() != username.casefold():
            raise ProviderError(ProviderErrorCode.CONFIGURATION)

        totals: dict[tuple[tuple[str, str], ...], dict[str, tuple[Decimal, str]]] = {}
        missing: dict[tuple[tuple[str, str], ...], set[str]] = {}
        for item in report.usageItems:
            if report_type == "usage":
                timestamp = datetime.fromisoformat(item.date.replace("Z", "+00:00"))
                if timestamp.utcoffset() is not None:
                    timestamp = timestamp.astimezone(UTC)
                if timestamp.year != year or timestamp.month != month:
                    raise ValueError("Usage date is outside the requested month")
                product = item.product.casefold()
                if product != "copilot" and not product.startswith("copilot "):
                    continue
            dimensions = {
                "product": item.product,
                "sku": item.sku,
                "unit_type": item.unitType,
                "report_type": report_type,
            }
            if report_type != "usage":
                dimensions["model"] = item.model
            if item.pricePerUnit is not None:
                price = format(item.pricePerUnit, "f")
                if "." in price:
                    price = price.rstrip("0").rstrip(".")
                dimensions["price_per_unit"] = "0" if item.pricePerUnit == 0 else price
            group_key = tuple(sorted(dimensions.items()))
            group = totals.setdefault(group_key, {})
            missing_metrics = missing.setdefault(group_key, set())

            fields: dict[str, tuple[str, str]] = {}
            if report_type == "ai_credit":
                for kind in ("gross", "discount", "net"):
                    fields[f"{kind}Quantity"] = (
                        f"billing.ai_credits.{kind}_quantity",
                        item.unitType,
                    )
                    fields[f"{kind}Amount"] = (f"billing.amount.{kind}", "source_amount")
                fields.update(
                    {field: (metric, "tokens") for field, metric in TOKEN_METRICS.items()}
                )
            elif report_type == "premium_request":
                for kind in ("gross", "discount", "net"):
                    suffix = "quantity" if kind == "gross" else f"{kind}_quantity"
                    fields[f"{kind}Quantity"] = (
                        f"billing.premium_requests.{suffix}",
                        item.unitType,
                    )
                    fields[f"{kind}Amount"] = (
                        f"billing.premium_requests.amount.{kind}",
                        "source_amount",
                    )
            else:
                fields["quantity"] = ("billing.usage.quantity", item.unitType)
                for kind in ("gross", "discount", "net"):
                    fields[f"{kind}Amount"] = (f"billing.usage.amount.{kind}", "source_amount")

            for field, (metric, unit) in fields.items():
                value = getattr(item, field)
                if value is None:
                    # A subtotal with an unknown contributing value is not a complete total.
                    missing_metrics.add(metric)
                    continue
                value = Decimal(value)
                previous = group.get(metric, (Decimal(0), unit))[0]
                # Align both coefficients and leave room for a carry, independent
                # of the caller's Decimal context and the source's precision.
                previous_exponent = previous.as_tuple().exponent
                value_exponent = value.as_tuple().exponent
                if not isinstance(previous_exponent, int) or not isinstance(value_exponent, int):
                    raise ValueError("Only finite report values can be summed")
                exponent = min(previous_exponent, value_exponent)
                with localcontext() as context:
                    context.prec = max(previous.adjusted(), value.adjusted(), 0) - exponent + 2
                    group[metric] = (previous + value, unit)

        observations = []
        for dimensions, metrics in sorted(totals.items()):
            identity = [username.casefold(), report_type, year, month, list(dimensions)]
            key = hashlib.sha256(
                json.dumps(identity, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            for metric, (value, unit) in sorted(metrics.items()):
                if metric in missing[dimensions]:
                    continue
                observations.append(
                    MetricObservation(
                        idempotency_key=key,
                        provider_id=ProviderId.PERSONAL_BILLING,
                        metric_key=metric,
                        numeric_value=value,
                        unit=unit,
                        dimensions=dict(dimensions),
                        period_start=period_start,
                        period_end=period_end,
                        observed_at=observed_at,
                        metadata={
                            "source_type": "personal_billing",
                            "source_version": "2026-03-10",
                            "report_type": report_type,
                            "report_granularity": "month",
                        },
                    )
                )
        return observations
    except (ValueError, TypeError, OverflowError, ValidationError, DecimalException):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
