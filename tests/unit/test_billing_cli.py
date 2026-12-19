import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.providers.base import CollectionResult, ProviderError, ProviderErrorCode
from app.providers.personal_billing.client import BillingClient
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.providers.registry import create_provider_registry
from app.settings import AppSettings, ProviderId
from scripts import sync_once


def settings(tmp_path):
    return AppSettings(
        _env_file=None,
        data_provider=ProviderId.PERSONAL_BILLING,
        github_username="octocat",
        github_token="private-test-token",
        database_url="sqlite:///:memory:",
        config_path=tmp_path / "missing.yml",
    )


@pytest.mark.parametrize("partial,expected", [(False, 0), (True, 2)])
def test_cli_reports_counts_without_sensitive_payload(
    tmp_path, monkeypatch, capsys, partial, expected
):
    monkeypatch.setattr(sync_once, "load_settings", lambda: settings(tmp_path))
    calls = []

    async def run(synchronizer, *, force):
        calls.append(force)
        now = datetime.now(UTC)
        return CollectionResult(
            provider_id=ProviderId.PERSONAL_BILLING,
            collection_started_at=now,
            collection_completed_at=now,
            partial=partial,
            warnings=[ProviderErrorCode.PERMISSION] if partial else [],
        )

    monkeypatch.setattr(sync_once.BillingSynchronizer, "run", run)
    assert asyncio.run(sync_once.sync(True)) == expected
    assert calls == [True]
    output = capsys.readouterr().out
    assert "observations=0" in output
    assert "private-test-token" not in output


@pytest.mark.parametrize(
    "error,code",
    [
        (ProviderError(ProviderErrorCode.PERMISSION), "permission_denied"),
        (SQLAlchemyError("private-test-token"), "database_error"),
        (ValueError("private-test-token"), "configuration_error"),
    ],
)
def test_cli_sanitizes_errors(tmp_path, monkeypatch, capsys, error, code):
    monkeypatch.setattr(sync_once, "load_settings", lambda: settings(tmp_path))

    async def run(synchronizer, *, force):
        raise error

    monkeypatch.setattr(sync_once.BillingSynchronizer, "run", run)
    assert asyncio.run(sync_once.sync(False)) == 1
    output = capsys.readouterr().out
    assert code in output and "private-test-token" not in output


def test_cli_skips_early_invocation(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sync_once, "load_settings", lambda: settings(tmp_path))

    async def run(synchronizer, *, force):
        return None

    monkeypatch.setattr(sync_once.BillingSynchronizer, "run", run)
    assert asyncio.run(sync_once.sync(False)) == 0
    assert "skipped" in capsys.readouterr().out


def test_default_registry_initializes_personal_billing(tmp_path, monkeypatch):
    async def validate_identity(client, username):
        assert username == "octocat"

    monkeypatch.setattr(BillingClient, "validate_identity", validate_identity)

    async def initialize():
        provider = await create_provider_registry().initialize(settings(tmp_path))
        try:
            assert isinstance(provider, PersonalBillingProvider)
            assert provider.get_health().initialized
        finally:
            await provider.aclose()

    asyncio.run(initialize())
