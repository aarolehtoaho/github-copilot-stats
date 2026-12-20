"""Validate hosted configuration and apply migrations during the Vercel build."""

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config.loader import ConfigurationError, load_config
from app.database.engine import create_database_engine
from app.settings import load_settings


def main() -> int:
    try:
        settings = load_settings()
        if not settings.cron_secret or len(settings.cron_secret.get_secret_value()) < 16:
            raise ValueError("Vercel requires CRON_SECRET with at least 16 characters")
        load_config(settings)
        engine = create_database_engine(settings.database_url)
        try:
            if engine.dialect.name != "postgresql":
                raise ValueError("Vercel requires PostgreSQL")
            with engine.begin() as connection:
                connection.execute(text("SELECT pg_advisory_xact_lock(73824102)"))
                migration = Config("alembic.ini")
                migration.attributes["connection"] = connection
                command.upgrade(migration, "head")
        finally:
            engine.dispose()
    except (ConfigurationError, ValidationError, ValueError, OSError):
        print("Vercel preparation failed: configuration_error; check dashboard variables")
        return 1
    except SQLAlchemyError:
        print("Vercel preparation failed: database_error; check database access and migrations")
        return 1
    print("Vercel configuration validated and database migrated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
