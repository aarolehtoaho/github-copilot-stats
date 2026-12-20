from pathlib import Path

import yaml
from pydantic import ValidationError

from app.config.schema import AppConfig, DataSourceConfig, RootConfig
from app.settings import AppSettings


class ConfigurationError(RuntimeError):
    pass


def load_public_config(path: str | Path) -> RootConfig:
    config_path = Path(path)
    if not config_path.exists():
        raise ConfigurationError(f"Configuration file not found: {config_path}")

    try:
        with config_path.open("r", encoding="utf-8") as handle:
            raw_config = yaml.safe_load(handle) or {}
        return RootConfig.model_validate(raw_config)
    except yaml.YAMLError as exc:
        raise ConfigurationError("Configuration file contains invalid YAML") from exc
    except ValidationError as exc:
        raise ConfigurationError("Configuration file is invalid") from exc


def load_config(settings: AppSettings) -> RootConfig:
    if settings.public_config_yaml is not None:
        try:
            return RootConfig.model_validate(
                yaml.safe_load(settings.public_config_yaml.get_secret_value())
            )
        except (yaml.YAMLError, ValidationError) as error:
            raise ConfigurationError("PUBLIC_CONFIG_YAML is invalid") from error
    if settings.config_path.exists():
        return load_public_config(settings.config_path)
    return RootConfig(
        app=AppConfig(username=settings.username),
        data_source=DataSourceConfig(provider=settings.selected_provider),
    )
