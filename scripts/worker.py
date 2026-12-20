"""One polling worker per SQLite installation; the web process never collects."""

import asyncio
import fcntl
import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.loader import ConfigurationError, load_public_config
from app.config.schema import AppConfig, DataSourceConfig, RootConfig
from app.database.models import ProviderState
from app.settings import AppSettings, ProviderId, load_settings
from scripts.sync_once import sync


@contextmanager
def worker_lock(database_url: str) -> Iterator[None]:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("Worker requires a persistent SQLite database")
    path = Path(url.database).resolve().with_suffix(".worker.lock")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def next_delay(engine: Engine, provider_id: ProviderId, interval: timedelta) -> float:
    with Session(engine) as session:
        state = session.scalar(
            select(ProviderState).where(ProviderState.provider_id == provider_id)
        )
        if state is None or state.last_attempt_at is None:
            return 60
        remaining = (state.last_attempt_at + interval - datetime.now(UTC)).total_seconds()
        return max(60, remaining)


async def run_worker(settings: AppSettings, public: RootConfig, stop: asyncio.Event) -> None:
    if settings.data_provider == ProviderId.OPENTELEMETRY:
        raise ValueError("OpenTelemetry uses HTTP ingestion, not a polling worker")
    config = getattr(public.data_source, settings.selected_provider.value)
    engine = create_engine(settings.database_url)
    try:
        while not stop.is_set():
            status = await sync(force=False)
            print(f"Worker collection completed: exit_code={status}", flush=True)
            try:
                delay = next_delay(engine, settings.selected_provider, config.sync_interval_delta)
            except SQLAlchemyError:
                print("Worker scheduling failed: database_error", flush=True)
                delay = 60
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                continue
    finally:
        engine.dispose()


async def serve(settings: AppSettings, public: RootConfig) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await run_worker(settings, public, stop)
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)


def main() -> int:
    try:
        settings = load_settings()
        if settings.data_provider == ProviderId.OPENTELEMETRY:
            print("Worker unavailable: OpenTelemetry uses HTTP ingestion", flush=True)
            return 1
        public = (
            load_public_config(settings.config_path)
            if settings.config_path.exists()
            else RootConfig(
                app=AppConfig(username=settings.username),
                data_source=DataSourceConfig(provider=settings.selected_provider),
            )
        )
        with worker_lock(settings.database_url):
            asyncio.run(serve(settings, public))
        return 0
    except BlockingIOError:
        print("Worker startup failed: another worker owns this database", flush=True)
    except (ValidationError, ConfigurationError, ValueError):
        print("Worker startup failed: configuration_error", flush=True)
    except OSError:
        print("Worker startup failed: storage_error", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
