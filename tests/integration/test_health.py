from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.main import app


def test_health(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("GITHUB_USERNAME", "octocat")
    monkeypatch.setenv("DATA_PROVIDER", "personal_billing")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("CONFIG_PATH", "config/config.example.yml")
    url = f"sqlite:///{tmp_path / 'health.db'}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    monkeypatch.setenv("DATABASE_URL", url)

    with TestClient(app) as client:
        health = client.get("/health")
        ready = client.get("/ready")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json()["provider"] == "personal_billing"
