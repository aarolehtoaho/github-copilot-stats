"""Create a consistent SQLite backup without copying a live WAL database."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

from sqlalchemy.engine import make_url


def backup_database(database_url: str, destination: Path) -> None:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("Backup requires a persistent SQLite database")
    source = Path(url.database).resolve()
    destination = destination.resolve()
    if source == destination:
        raise ValueError("Backup must not replace the live database")
    deadline = monotonic() + 60

    def progress(status: int, remaining: int, total: int) -> None:
        if monotonic() > deadline:
            raise TimeoutError("Database backup timed out")

    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as connection:
        descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        try:
            with closing(sqlite3.connect(destination)) as target:
                connection.backup(target, pages=100, progress=progress)
                if target.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("Backup integrity check failed")
        except (sqlite3.Error, OSError, ValueError):
            destination.unlink()
            raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a checked SQLite backup; never overwrite.")
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    try:
        backup_database(
            os.environ.get("DATABASE_URL", "sqlite:///./data/copilot_stats.db"),
            arguments.destination,
        )
    except (sqlite3.Error, OSError, ValueError):
        print("Backup failed: verify database, destination, permissions, and locks")
        return 1
    print("Database backup completed and integrity checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
