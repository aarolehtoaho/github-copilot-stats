import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEMO_FILES = ("personal-billing.svg", "organisation.svg", "opentelemetry.svg")


@pytest.fixture
def workflow():
    return yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))


def test_ci_triggers_and_read_only_permissions(workflow):
    # Quoted "on" avoids PyYAML's YAML 1.1 interpretation of unquoted on as True.
    assert workflow["on"] == {"push": {"branches": ["main"]}, "pull_request": None}
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"test-and-demo"}
    job = workflow["jobs"]["test-and-demo"]
    assert job["runs-on"] == "ubuntu-latest"
    assert job["services"]["postgres"]["image"] == "postgres:17-alpine"
    assert job["services"]["postgres"]["ports"] == ["5432:5432"]
    assert "permissions" not in job
    assert all("permissions" not in step for step in job["steps"])
    checkout, setup = job["steps"][:2]
    assert checkout["uses"] == "actions/checkout@v4"
    assert checkout["with"]["persist-credentials"] is False
    assert setup["uses"] == "actions/setup-python@v5"
    assert setup["with"]["python-version"] == "3.12"


def test_ci_dependencies_tests_generation_and_upload(workflow):
    steps = workflow["jobs"]["test-and-demo"]["steps"]
    commands = [step["run"] for step in steps if "run" in step]
    assert commands[:6] == [
        "sudo apt-get update\nsudo apt-get install -y libcairo2 fontconfig nodejs\n",
        'pip install -e ".[dev]"',
        "ruff check .\nruff format --check .\n",
        'pyright --pythonpath "$(command -v python)"',
        "python -m pytest",
        "python scripts/generate_demo_cards.py",
    ]
    assert commands[6].splitlines() == [f"test -s docs/demo/{name}" for name in DEMO_FILES]
    assert commands[7].splitlines() == [
        "docker build -t copilot-stats:ci .",
        "python -m scripts.smoke_deployment --image copilot-stats:ci",
    ]
    test_step = next(step for step in steps if step["name"] == "Run entire test suite")
    assert test_step["env"]["TEST_POSTGRES_URL"].startswith("postgresql://")
    assert steps[-2]["uses"] == "actions/upload-artifact@v4"
    assert steps[-2]["with"] == {
        "name": "demo-cards",
        "path": "docs/demo",
        "if-no-files-found": "error",
    }
    assert all("if" not in step and not step.get("continue-on-error") for step in steps[:-1])
    diagnostics = steps[-1]
    assert diagnostics["if"] == "always()"
    assert diagnostics["uses"] == "actions/upload-artifact@v4"
    assert diagnostics["with"]["name"] == "provider-previews"
    assert diagnostics["with"]["path"].splitlines() == [
        "agents/artifacts/provider-previews/",
        "/tmp/pytest-of-runner/**/agents/artifacts/provider-previews/",
    ]


@pytest.mark.parametrize("invalid_file", [None, *DEMO_FILES])
@pytest.mark.parametrize("missing", [False, True])
def test_demo_verification_rejects_missing_or_empty_files(
    workflow, tmp_path, invalid_file, missing
):
    output = tmp_path / "docs/demo"
    output.mkdir(parents=True)
    for name in DEMO_FILES:
        if name == invalid_file and missing:
            continue
        (output / name).write_text("" if name == invalid_file else "<svg/>", encoding="utf-8")
    command = next(
        step["run"]
        for step in workflow["jobs"]["test-and-demo"]["steps"]
        if step["name"] == "Verify demo cards"
    )
    result = subprocess.run(["bash", "-e", "-c", command], cwd=tmp_path, check=False)
    assert (result.returncode == 0) is (invalid_file is None)
