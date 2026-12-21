import re
from datetime import timedelta
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.filters import HistoryFilters
from app.settings import ProviderId


def sync_interval(value: str) -> timedelta:
    match = re.fullmatch(r"([1-9][0-9]*)(m|h|d)", value)
    if match is None:
        raise ValueError("sync_interval must use minutes, hours, or days")
    number, unit = match.groups()
    seconds = int(number) * {"m": 60, "h": 3600, "d": 86400}[unit]
    if not 3600 <= seconds <= 365 * 86400:
        raise ValueError("sync_interval must be between one hour and 365 days")
    return timedelta(seconds=seconds)


class PersonalBillingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sync_interval: str = "6h"
    include_premium_requests: bool = True
    include_ai_credits: bool = True
    include_total_usage: bool = False
    backfill_months: int = Field(default=24, ge=1, le=24)

    @property
    def sync_interval_delta(self) -> timedelta:
        return sync_interval(self.sync_interval)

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
    max_days_per_sync: int = Field(default=31, ge=1, le=365)
    download_allowed_hosts: tuple[str, ...] = Field(default=(), max_length=32)

    @property
    def sync_interval_delta(self) -> timedelta:
        return sync_interval(self.sync_interval)

    @field_validator("download_allowed_hosts")
    @classmethod
    def validate_download_hosts(cls, hosts: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(host.casefold() for host in hosts)
        if any(re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", host) is None for host in normalized):
            raise ValueError("Download hosts must be exact DNS names without wildcards or URLs")
        return normalized

    @model_validator(mode="after")
    def validate_collection_options(self) -> Self:
        _ = self.sync_interval_delta
        if self.organisation and self.enterprise:
            raise ValueError("Choose only one organization or enterprise")
        return self


class OpenTelemetryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    content_capture: bool = False
    require_authentication: bool = True
    accepted_clock_skew_seconds: int = Field(default=300, ge=0, le=3600)
    retention_days: int = Field(default=0, ge=0)
    sync_interval: str = "1h"
    max_payload_bytes: int = Field(default=1_048_576, ge=1024, le=16_777_216)
    requests_per_minute: int = Field(default=60, ge=1, le=6000)

    @model_validator(mode="after")
    def validate_privacy(self) -> Self:
        if self.content_capture or not self.require_authentication:
            raise ValueError("OpenTelemetry requires authentication and forbids content capture")
        return self

    @property
    def sync_interval_delta(self) -> timedelta:
        return sync_interval(self.sync_interval)


class DataSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: ProviderId
    personal_billing: PersonalBillingConfig = Field(default_factory=PersonalBillingConfig)
    organisation: OrganisationConfig = Field(default_factory=OrganisationConfig)
    opentelemetry: OpenTelemetryConfig = Field(default_factory=OpenTelemetryConfig)


class HistoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: Literal[7, 14, 28, 30, 90, 180, 365, "all"] = 30
    filters: HistoryFilters = Field(default_factory=HistoryFilters)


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

    theme: Literal["light", "dark", "midnight"] = "dark"
    layout: Literal["compact", "default", "full"] = "default"
    show_updated_at: bool = True
    title: str | None = Field(default=None, max_length=80)
    footer: str | None = Field(default=None, max_length=120)
    number_format: Literal["exact", "compact", "rounded"] = "exact"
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
