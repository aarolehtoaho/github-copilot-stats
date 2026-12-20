import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config.loader import ConfigurationError, load_config
from app.database.engine import database_url
from app.settings import AppSettings, load_settings


def test_hosted_yaml_overrides_local_file_and_drives_provider(monkeypatch, tmp_path):
    path = tmp_path / "config.yml"
    path.write_text("not valid configuration")
    monkeypatch.setenv("CONFIG_PATH", str(path))
    monkeypatch.delenv("DATA_PROVIDER", raising=False)
    # Avoid local .env provider precedence in this isolated loader test.
    monkeypatch.setattr("app.settings.DotEnvSettingsSource", lambda _: lambda: {})
    monkeypatch.setenv("GITHUB_USERNAME", "alice")
    monkeypatch.setenv("OTEL_INGEST_TOKEN", "synthetic-secret")
    monkeypatch.setenv(
        "PUBLIC_CONFIG_YAML",
        json.dumps(
            {
                "app": {"username": "alice"},
                "data_source": {"provider": "opentelemetry"},
                "card": {"theme": "midnight", "layout": "compact"},
            }
        ),
    )
    settings = load_settings()
    assert settings.selected_provider.value == "opentelemetry"
    assert load_config(settings).card.theme == "midnight"
    from pydantic import SecretStr

    settings.public_config_yaml = SecretStr("bad yaml: [")
    with pytest.raises(ConfigurationError, match="PUBLIC_CONFIG_YAML is invalid"):
        load_config(settings)


def test_vercel_rejects_ephemeral_database_and_missing_cron_key():
    values = {
        "_env_file": None,
        "vercel": True,
        "github_username": "alice",
        "data_provider": "personal_billing",
        "github_token": "synthetic-token",
    }
    with pytest.raises(ValidationError, match="persistent PostgreSQL"):
        AppSettings.model_validate(values)
    with pytest.raises(ValidationError, match="CRON_SECRET"):
        AppSettings.model_validate({**values, "database_url": "postgresql://localhost/test"})
    assert database_url("postgres://localhost/test").drivername == "postgresql+psycopg"


def test_vercel_configuration_uses_secret_free_bundle_and_protected_cron():
    config = json.loads(Path("vercel.json").read_text())
    assert config["buildCommand"] == "python -m scripts.prepare_vercel"
    assert config["crons"] == [{"path": "/api/internal/sync", "schedule": "0 0 * * *"}]
    exclusions = config["functions"]["app/main.py"]["excludeFiles"]
    assert ".env*" in exclusions and "config/config.yml" in exclusions and "data/**" in exclusions


def test_vercel_build_rejects_invalid_yaml_without_printing_values(monkeypatch, capsys):
    from scripts.prepare_vercel import main

    settings = AppSettings.model_validate(
        {
            "_env_file": None,
            "data_provider": "personal_billing",
            "github_username": "alice",
            "github_token": "synthetic-private-token",
            "cron_secret": "synthetic-cron-secret",
            "database_url": "postgresql://localhost/test",
            "public_config_yaml": "private-setting: [synthetic-private-token",
        }
    )
    monkeypatch.setattr("scripts.prepare_vercel.load_settings", lambda: settings)
    assert main() == 1
    output = capsys.readouterr().out
    assert "configuration_error" in output
    assert "synthetic-private-token" not in output
