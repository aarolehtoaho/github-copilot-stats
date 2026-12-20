import os
from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, DotEnvSettingsSource, SettingsConfigDict


class ProviderId(StrEnum):
    PERSONAL_BILLING = "personal_billing"
    ORGANISATION = "organisation"
    OPENTELEMETRY = "opentelemetry"


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "0.0.0.0"
    app_port: int = Field(default=8000, ge=1, le=65535)
    app_secret_key: SecretStr = SecretStr("replace-me")
    github_username: str | None = None
    data_provider: ProviderId | None = None
    github_token: SecretStr | None = None
    github_organisation: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GITHUB_ORGANISATION", "GITHUB_ORG"),
    )
    github_enterprise: str | None = None
    database_url: str = "sqlite:///./data/copilot_stats.db"
    public_base_url: str = "http://localhost:8000"
    otel_ingest_token: SecretStr | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    config_path: Path = Path("config/config.yml")

    @property
    def selected_provider(self) -> ProviderId:
        if self.data_provider is None:
            raise ValueError("A provider must be selected")
        return self.data_provider

    @property
    def username(self) -> str:
        if not self.github_username:
            raise ValueError("GITHUB_USERNAME is required")
        return self.github_username

    @model_validator(mode="after")
    def validate_selected_provider(self) -> "AppSettings":
        if self.data_provider is None:
            raise ValueError(
                "DATA_PROVIDER or data_source.provider must select exactly one provider"
            )

        if not self.github_username:
            raise ValueError("GITHUB_USERNAME is required")

        if self.data_provider == ProviderId.PERSONAL_BILLING:
            if not self.github_token:
                raise ValueError("GITHUB_TOKEN is required for personal_billing")

        if self.data_provider == ProviderId.ORGANISATION:
            if not self.github_token:
                raise ValueError("GITHUB_TOKEN is required for organisation")
            if not self.github_organisation and not self.github_enterprise:
                raise ValueError(
                    "GITHUB_ORGANISATION or GITHUB_ENTERPRISE is required for organisation"
                )
            if self.github_organisation and self.github_enterprise:
                raise ValueError(
                    "Configure only GITHUB_ORGANISATION or GITHUB_ENTERPRISE, not both"
                )

        if self.data_provider == ProviderId.OPENTELEMETRY:
            if not self.otel_ingest_token:
                raise ValueError("OTEL_INGEST_TOKEN is required for opentelemetry")

        return self


def load_settings() -> AppSettings:
    dotenv = DotEnvSettingsSource(AppSettings)()
    config_path = Path(
        os.getenv("CONFIG_PATH", str(dotenv.get("config_path", "config/config.yml")))
    )
    values: dict[str, object] = {}

    if "DATA_PROVIDER" not in os.environ and "data_provider" not in dotenv and config_path.exists():
        try:
            with config_path.open("r", encoding="utf-8") as handle:
                raw_config = yaml.safe_load(handle) or {}
            yaml_provider = raw_config.get("data_source", {}).get("provider")
            if yaml_provider:
                values["data_provider"] = yaml_provider
        except (OSError, yaml.YAMLError):
            pass

    if config_path.exists():
        values["config_path"] = config_path

    return AppSettings.model_validate(values)
