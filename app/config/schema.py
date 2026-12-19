import re
from datetime import timedelta
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.settings import ProviderId


class PersonalBillingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sync_interval: str = "6h"
    include_premium_requests: bool = True
    include_ai_credits: bool = True
    include_total_usage: bool = False
    backfill_months: int = Field(default=24, ge=1, le=24)

    @property
    def sync_interval_delta(self) -> timedelta:
        match = re.fullmatch(r"([1-9][0-9]*)(m|h|d)", self.sync_interval)
        if match is None:
            raise ValueError("Billing sync_interval must use minutes, hours, or days")
        number, unit = match.groups()
        seconds = int(number) * {"m": 60, "h": 3600, "d": 86400}[unit]
        if seconds > 365 * 86400:
            raise ValueError("Billing sync_interval must not exceed 365 days")
        return timedelta(seconds=seconds)

    @model_validator(mode="after")
    def validate_collection_options(self) -> Self:
        if self.sync_interval_delta < timedelta(hours=1):
            raise ValueError("Billing sync_interval must be at least one hour")
        if not (
            self.include_ai_credits or self.include_premium_requests or self.include_total_usage
        ):
            raise ValueError("Enable at least one personal billing report")
        return self


class OrganisationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["organisation", "enterprise"] = "organisation"
    organisation: str | None = None
    enterprise: str | None = None
    sync_interval: str = "24h"
    backfill_days: int = Field(default=365, ge=1, le=365)


class OpenTelemetryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    content_capture: bool = False
    require_authentication: bool = True
    accepted_clock_skew_seconds: int = Field(default=300, ge=0, le=3600)
    retention_days: int = Field(default=0, ge=0)


class DataSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: ProviderId
    personal_billing: PersonalBillingConfig = Field(default_factory=PersonalBillingConfig)
    organisation: OrganisationConfig = Field(default_factory=OrganisationConfig)
    opentelemetry: OpenTelemetryConfig = Field(default_factory=OpenTelemetryConfig)


class HistoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: Literal[7, 14, 28, 30, 90, 180, 365, "all"] = 30


class StatsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    history: HistoryConfig = Field(default_factory=HistoryConfig)


class CardSectionsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: bool = True
    token_usage: bool = True
    billing: bool = True
    languages: bool = True
    agent_activity: bool = True


class CardConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme: Literal["light", "dark"] = "dark"
    layout: Literal["compact", "default", "full"] = "default"
    show_updated_at: bool = True
    sections: CardSectionsConfig = Field(default_factory=CardSectionsConfig)


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str


class PublicJsonConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True


class ApiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_json: PublicJsonConfig = Field(default_factory=PublicJsonConfig)
    cache_ttl_seconds: int = Field(default=300, ge=0)


class RootConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: AppConfig
    data_source: DataSourceConfig
    stats: StatsConfig = Field(default_factory=StatsConfig)
    card: CardConfig = Field(default_factory=CardConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
