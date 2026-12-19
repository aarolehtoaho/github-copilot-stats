from pathlib import Path

import yaml
from pydantic import ValidationError

from app.config.schema import RootConfig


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
