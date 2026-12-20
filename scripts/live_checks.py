"""Local credential availability checks; never print or persist secret values."""

from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

from app.settings import ProviderId

LIVE_KEYS = (
    "GITHUB_USERNAME",
    "GITHUB_TOKEN",
    "GITHUB_ORGANISATION",
    "GITHUB_ENTERPRISE",
    "OTEL_INGEST_TOKEN",
)


def read_live_environment(path: Path, environment: Mapping[str, str]) -> dict[str, str]:
    local = dotenv_values(path, interpolate=False) if path.exists() else {}
    return {
        key: environment[key] if key in environment else local.get(key) or "" for key in LIVE_KEYS
    }


def is_placeholder(value: str) -> bool:
    normalized = value.strip().casefold()
    return not normalized or any(
        marker in normalized
        for marker in (
            "${",
            "replace",
            "placeholder",
            "your-github-username",
            "your-organization",
            "synthetic",
        )
    )


def missing_live_values(provider: ProviderId, values: Mapping[str, str]) -> tuple[str, ...]:
    required = ["GITHUB_USERNAME"]
    if provider == ProviderId.OPENTELEMETRY:
        required.append("OTEL_INGEST_TOKEN")
    else:
        required.append("GITHUB_TOKEN")
    missing = [key for key in required if is_placeholder(values.get(key, ""))]
    if provider == ProviderId.ORGANISATION and all(
        is_placeholder(values.get(key, "")) for key in ("GITHUB_ORGANISATION", "GITHUB_ENTERPRISE")
    ):
        missing.append("GITHUB_ORGANISATION or GITHUB_ENTERPRISE")
    return tuple(missing)
