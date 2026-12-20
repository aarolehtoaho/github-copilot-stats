import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.settings import ProviderId
from scripts.live_checks import missing_live_values, read_live_environment


def test_live_environment_uses_only_known_keys_and_environment_precedence(tmp_path):
    path = tmp_path / ".env"
    path.write_text("GITHUB_USERNAME=from-file\nGITHUB_TOKEN=${OTHER}\nOTHER=hidden\n")
    values = read_live_environment(path, {"GITHUB_USERNAME": "from-env", "UNRELATED": "hidden"})
    assert values["GITHUB_USERNAME"] == "from-env"
    assert values["GITHUB_TOKEN"] == "${OTHER}"
    assert "OTHER" not in values and "UNRELATED" not in values


def test_live_credentials_report_placeholders_without_values():
    values = {"GITHUB_USERNAME": "your-github-username", "GITHUB_TOKEN": "github_pat_REPLACE_ME"}
    assert missing_live_values(ProviderId.PERSONAL_BILLING, values) == (
        "GITHUB_USERNAME",
        "GITHUB_TOKEN",
    )
    assert "GITHUB_ORGANISATION or GITHUB_ENTERPRISE" in missing_live_values(
        ProviderId.ORGANISATION, values
    )
    assert "OTEL_INGEST_TOKEN" in missing_live_values(ProviderId.OPENTELEMETRY, values)


def test_live_provider_credentials_are_independent():
    values = {"GITHUB_USERNAME": "alice", "OTEL_INGEST_TOKEN": "a-valid-local-key"}
    assert missing_live_values(ProviderId.OPENTELEMETRY, values) == ()
    assert missing_live_values(ProviderId.PERSONAL_BILLING, values) == ("GITHUB_TOKEN",)
    assert read_live_environment(Path("/nonexistent-example-file"), {})["GITHUB_TOKEN"] == ""


@pytest.mark.parametrize("ci, arguments", [(True, ["--run-live"]), (False, [])])
def test_live_suite_never_runs_in_ci_or_without_opt_in(ci, arguments):
    environment = {
        key: value for key, value in os.environ.items() if key not in {"CI", "GITHUB_ACTIONS"}
    }
    if ci:
        environment["CI"] = "true"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/live", "-rs", *arguments],
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout
    assert "3 skipped" in result.stdout
    assert ("never run in CI" if ci else "require --run-live") in result.stdout
