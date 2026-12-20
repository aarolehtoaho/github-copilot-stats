from enum import StrEnum
from typing import Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.observations import MetricObservation, UtcDatetime
from app.providers.capabilities import ProviderCapabilities
from app.settings import ProviderId


class ProviderErrorCode(StrEnum):
    CONFIGURATION = "configuration_error"
    AUTHENTICATION = "authentication_failure"
    PERMISSION = "permission_denied"
    UNSUPPORTED = "unsupported_endpoint_or_plan"
    RATE_LIMITED = "rate_limited"
    SOURCE_UNAVAILABLE = "source_unavailable"
    INVALID_PAYLOAD = "invalid_payload"
    PARTIAL_REPORT = "partial_report"


class ProviderError(Exception):
    def __init__(self, code: ProviderErrorCode) -> None:
        self.code = code
        super().__init__(code.value)


class ProviderHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: ProviderId
    initialized: bool = False
    last_success_at: UtcDatetime | None = None
    last_attempt_at: UtcDatetime | None = None
    source_updated_at: UtcDatetime | None = None
    source_history_start: UtcDatetime | None = None
    last_error_code: ProviderErrorCode | None = None


class CollectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: ProviderId
    collection_started_at: UtcDatetime
    collection_completed_at: UtcDatetime
    source_updated_at: UtcDatetime | None = None
    observations: list[MetricObservation] = Field(default_factory=list)
    warnings: list[ProviderErrorCode] = Field(default_factory=list)
    partial: bool = False
    # Internal only: checkpoints must never be returned by public routes.
    checkpoint: dict[str, str | int | bool | None] | None = None

    @model_validator(mode="after")
    def validate_collection(self) -> Self:
        if self.collection_completed_at < self.collection_started_at:
            raise ValueError("Collection completion precedes start")
        if any(row.provider_id != self.provider_id for row in self.observations):
            raise ValueError("Collection cannot mix providers")
        return self


@runtime_checkable
class Provider(Protocol):
    async def validate_configuration(self) -> None: ...

    def get_capabilities(self) -> ProviderCapabilities: ...

    async def collect(self) -> CollectionResult: ...

    def get_health(self) -> ProviderHealth: ...

    async def aclose(self) -> None: ...
