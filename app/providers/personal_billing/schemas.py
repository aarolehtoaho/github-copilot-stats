"""Strict, allowlisted shapes for the 2026-03-10 GitHub billing API."""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, model_validator


def source_number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError("Expected an exact JSON number")
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("Expected a finite JSON number")
    return result


Number = Annotated[Decimal, BeforeValidator(source_number)]
TokenCount = Annotated[StrictInt, Field(ge=0)]


class SourceModel(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)


class TimePeriod(SourceModel):
    year: Annotated[StrictInt, Field(ge=1, le=9999)]
    month: Annotated[StrictInt, Field(ge=1, le=12)] | None = None
    day: Annotated[StrictInt, Field(ge=1, le=31)] | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_null_filters(cls, value: object) -> object:
        if isinstance(value, dict) and any(
            key in value and value[key] is None for key in ("month", "day")
        ):
            raise ValueError("Period filters must be integers when supplied")
        return value


class BillingItem(SourceModel):
    product: str
    sku: str
    model: str
    unitType: str
    pricePerUnit: Number | None = None
    grossQuantity: Number | None = None
    grossAmount: Number | None = None
    discountQuantity: Number | None = None
    discountAmount: Number | None = None
    netQuantity: Number | None = None
    netAmount: Number | None = None


class AiCreditItem(BillingItem):
    tokenInput: TokenCount | None = None
    tokenOutput: TokenCount | None = None
    tokenImageInput: TokenCount | None = None
    tokenImageOutput: TokenCount | None = None
    tokenCacheRead: TokenCount | None = None
    tokenCacheWrite: TokenCount | None = None


class AiCreditReport(SourceModel):
    timePeriod: TimePeriod
    user: str
    usageItems: list[AiCreditItem]


class PremiumRequestReport(SourceModel):
    timePeriod: TimePeriod
    user: str
    usageItems: list[BillingItem]


class UsageItem(SourceModel):
    date: str
    product: str
    sku: str
    quantity: StrictInt
    unitType: str
    pricePerUnit: Number | None = None
    grossAmount: Number | None = None
    discountAmount: Number | None = None
    netAmount: Number | None = None


class UsageReport(SourceModel):
    usageItems: list[UsageItem]
    # Some envelopes may include these; validate rather than trust them if present.
    timePeriod: TimePeriod | None = None
    user: str | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_null_identity(cls, value: object) -> object:
        if isinstance(value, dict) and any(
            key in value and value[key] is None for key in ("timePeriod", "user")
        ):
            raise ValueError("Envelope identity cannot be null when supplied")
        return value
