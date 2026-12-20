from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import NullPool


def database_url(value: str) -> URL:
    url = make_url(value)
    if url.get_backend_name() in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")
    if url.get_backend_name() != "sqlite":
        raise ValueError("Only SQLite and PostgreSQL are supported")
    return url


def create_database_engine(value: str) -> Engine:
    url = database_url(value)
    if url.get_backend_name() == "sqlite":
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(
        url,
        poolclass=NullPool,
        connect_args={
            "connect_timeout": 10,
            "prepare_threshold": None,
            "options": url.query.get("options", "-c statement_timeout=30000 -c lock_timeout=10000"),
        },
    )
