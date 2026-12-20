import asyncio
import sqlite3
from datetime import timedelta

import pytest
from sqlalchemy import create_engine

from app.config.schema import RootConfig
from app.database.base import Base
from app.settings import AppSettings, ProviderId
from scripts.backup_database import backup_database
from scripts.worker import next_delay, run_worker, worker_lock


def test_backup_includes_committed_wal_and_can_be_restored(tmp_path):
    source, backup = tmp_path / "live.db", tmp_path / "backup.db"
    with sqlite3.connect(source) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE observations(value TEXT)")
        connection.execute("INSERT INTO observations VALUES ('123.45678901234567890')")
        connection.commit()
        backup_database(f"sqlite:///{source}", backup)
        with sqlite3.connect(backup) as restored:
            assert restored.execute("SELECT value FROM observations").fetchone() == (
                "123.45678901234567890",
            )
        with pytest.raises(FileExistsError):
            backup_database(f"sqlite:///{source}", backup)
        with pytest.raises(ValueError):
            backup_database(f"sqlite:///{source}", source)
    assert backup.stat().st_mode & 0o777 == 0o600


def test_backup_missing_source_is_not_created(tmp_path):
    source, backup = tmp_path / "missing.db", tmp_path / "backup.db"
    with pytest.raises(sqlite3.OperationalError):
        backup_database(f"sqlite:///{source}", backup)
    assert not source.exists() and not backup.exists()


def test_worker_lock_prevents_duplicate_workers_and_releases_on_error(tmp_path):
    url = f"sqlite:///{tmp_path / 'stats.db'}"
    with pytest.raises(RuntimeError), worker_lock(url):
        with pytest.raises(BlockingIOError), worker_lock(url):
            pytest.fail("Second worker acquired the database lock")
        raise RuntimeError("stop")
    with worker_lock(url):
        pass


@pytest.mark.parametrize("status", [0, 1, 2])
def test_worker_retries_results_and_stops_during_wait(tmp_path, monkeypatch, status):
    url = f"sqlite:///{tmp_path / 'stats.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    settings = AppSettings(
        _env_file=None,
        data_provider=ProviderId.PERSONAL_BILLING,
        github_username="alice",
        github_token="synthetic-token",
        database_url=url,
    )
    public = RootConfig(app={"username": "alice"}, data_source={"provider": "personal_billing"})
    calls = []

    async def scenario():
        stop = asyncio.Event()

        async def collect(*, force):
            calls.append(force)
            if len(calls) == 2:
                asyncio.get_running_loop().call_soon(stop.set)
            return status

        monkeypatch.setattr("scripts.worker.sync", collect)
        monkeypatch.setattr("scripts.worker.next_delay", lambda *args: 0)
        await asyncio.wait_for(run_worker(settings, public, stop), timeout=1)

    asyncio.run(scenario())
    assert calls == [False, False]


def test_worker_uses_persisted_attempt_deadline(tmp_path):
    from datetime import UTC, datetime

    from sqlalchemy.orm import Session

    from app.database.models import ProviderState

    engine = create_engine(f"sqlite:///{tmp_path / 'stats.db'}")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session, session.begin():
            session.add(
                ProviderState(
                    provider_id=ProviderId.PERSONAL_BILLING,
                    checkpoint={},
                    last_attempt_at=datetime.now(UTC),
                )
            )
        assert 21590 <= next_delay(engine, ProviderId.PERSONAL_BILLING, timedelta(hours=6)) <= 21600
    finally:
        engine.dispose()


def test_worker_rejects_event_driven_provider(monkeypatch):
    monkeypatch.setenv("DATA_PROVIDER", "opentelemetry")
    monkeypatch.setenv("GITHUB_USERNAME", "alice")
    monkeypatch.setenv("OTEL_INGEST_TOKEN", "synthetic-token")
    from scripts.worker import main

    assert main() == 1
