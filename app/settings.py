import os
from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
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
        hide_input_in_errors=True,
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
    public_config_yaml: SecretStr | None = None
    cron_secret: SecretStr | None = None
    vercel: bool = False

    @field_validator("public_config_yaml", "cron_secret", mode="before")
    @classmethod
    def optional_hosted_values(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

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
        if self.vercel:
            from app.database.engine import database_url

            if database_url(self.database_url).get_backend_name() != "postgresql":
                raise ValueError("Vercel requires persistent PostgreSQL, not local SQLite")
            if not self.cron_secret or len(self.cron_secret.get_secret_value()) < 16:
                raise ValueError("Vercel requires CRON_SECRET with at least 16 characters")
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

    yaml_content = os.getenv("PUBLIC_CONFIG_YAML", dotenv.get("public_config_yaml"))
    if isinstance(yaml_content, str) and not yaml_content.strip():
        yaml_content = None
    if (
        "DATA_PROVIDER" not in os.environ
        and "data_provider" not in dotenv
        and (yaml_content is not None or config_path.exists())
    ):
        try:
            raw_config = (
                yaml.safe_load(
                    yaml_content
                    if yaml_content is not None
                    else config_path.read_text(encoding="utf-8")
                )
                or {}
            )
            if not isinstance(raw_config, dict) or not isinstance(
                raw_config.get("data_source"), dict
            ):
                raise ValueError("Configuration must contain a data_source mapping")
            yaml_provider = raw_config.get("data_source", {}).get("provider")
            if yaml_provider:
                values["data_provider"] = yaml_provider
        except (OSError, yaml.YAMLError):
            pass

    if config_path.exists():
        values["config_path"] = config_path

    return AppSettings.model_validate(values)
