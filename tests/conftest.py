import os

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Run local credential-backed checks; always disabled in CI",
    )


def pytest_collection_modifyitems(config, items):
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        reason = "Local live checks never run in CI"
    elif not config.getoption("--run-live"):
        reason = "Local live checks require --run-live"
    else:
        return
    for item in items:
        if item.get_closest_marker("live") is not None:
            item.add_marker(pytest.mark.skip(reason=reason))
