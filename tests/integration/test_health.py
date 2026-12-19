from fastapi.testclient import TestClient

from app.main import app


def test_health(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_USERNAME", "octocat")
    monkeypatch.setenv("DATA_PROVIDER", "personal_billing")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("CONFIG_PATH", "config/config.example.yml")

    with TestClient(app) as client:
        health = client.get("/health")
        ready = client.get("/ready")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json()["provider"] == "personal_billing"
