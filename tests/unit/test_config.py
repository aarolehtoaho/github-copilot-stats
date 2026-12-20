from pathlib import Path

import pytest

from app.config.loader import ConfigurationError, load_public_config


def test_complete_example_config_loads() -> None:
    config = load_public_config(Path("config/config.example.yml"))
    assert config.app.username == "your-github-username"
    assert config.data_source.provider.value == "personal_billing"
    assert config.stats.history.period == 30


@pytest.mark.parametrize("provider", ["personal_billing", "organisation", "opentelemetry"])
def test_example_config_with_each_provider_environment(monkeypatch, provider):
    from app.settings import load_settings
    from scripts.validate_config import main

    monkeypatch.setenv("CONFIG_PATH", "config/config.example.yml")
    monkeypatch.setenv("DATA_PROVIDER", provider)
    monkeypatch.setenv("GITHUB_USERNAME", "synthetic-user")
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-token")
    monkeypatch.setenv("GITHUB_ORGANISATION", "synthetic-org")
    monkeypatch.delenv("GITHUB_ENTERPRISE", raising=False)
    monkeypatch.setenv("OTEL_INGEST_TOKEN", "synthetic-token")
    assert load_settings().data_provider.value == provider
    assert main() == 0


@pytest.mark.parametrize("options", [{"content_capture": True}, {"require_authentication": False}])
def test_telemetry_cannot_disable_privacy_or_authentication(options):
    from pydantic import ValidationError

    from app.config.schema import OpenTelemetryConfig

    with pytest.raises(ValidationError, match="requires authentication"):
        OpenTelemetryConfig(**options)


def test_history_period_and_filters_are_configurable(tmp_path: Path) -> None:
    path = tmp_path / "config.yml"
    path.write_text(
        """
app:
  username: octocat
data_source:
  provider: personal_billing
stats:
  history:
    period: 90
    filters:
      exclude:
        - dimension: model
          values: [Auto]
""",
        encoding="utf-8",
    )
    config = load_public_config(path)
    assert config.stats.history.period == 90
    assert config.stats.history.filters.active
    assert config.stats.history.filters.include == ()
    assert config.stats.history.filters.exclude[0].dimension == "model"


def test_history_filter_dimensions_are_validated(tmp_path: Path) -> None:
    path = tmp_path / "config.yml"
    path.write_text(
        """
app:
  username: octocat
data_source:
  provider: personal_billing
stats:
  history:
    filters:
      include:
        - dimension: not_a_dimension
          values: [anything]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="invalid"):
        load_public_config(path)


def test_unknown_config_key_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yml"
    path.write_text(
        """
app:
  username: octocat
  unknown_key: true
data_source:
  provider: personal_billing
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="invalid"):
        load_public_config(path)


def test_invalid_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yml"
    path.write_text("data_source: [unterminated", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="YAML"):
        load_public_config(path)
