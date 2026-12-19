from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.settings import ProviderId


class PersonalBillingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sync_interval: str = "6h"
    include_premium_requests: bool = True
    include_ai_credits: bool = True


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
