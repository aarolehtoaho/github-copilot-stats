from pathlib import Path

import pytest

from app.config.loader import ConfigurationError, load_public_config


def test_complete_example_config_loads() -> None:
    config = load_public_config(Path("config/config.example.yml"))
    assert config.app.username == "your-github-username"
    assert config.data_source.provider.value == "personal_billing"
    assert config.stats.history.period == 30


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
