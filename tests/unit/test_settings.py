import pytest
from pydantic import ValidationError

from app.settings import AppSettings, ProviderId


def test_personal_billing_requires_username_and_token() -> None:
    with pytest.raises(ValidationError, match="GITHUB_TOKEN is required"):
        AppSettings(
            github_username="octocat",
            data_provider=ProviderId.PERSONAL_BILLING,
            github_token=None,
        )


def test_organisation_requires_scope_and_token() -> None:
    with pytest.raises(ValidationError, match="GITHUB_ORGANISATION or GITHUB_ENTERPRISE"):
        AppSettings(
            github_username="octocat",
            data_provider=ProviderId.ORGANISATION,
            github_token="test-token",
        )

    with pytest.raises(ValidationError, match="not both"):
        AppSettings(
            github_username="octocat",
            data_provider=ProviderId.ORGANISATION,
            github_token="test-token",
            github_organisation="example",
            github_enterprise="example",
        )


def test_organisation_accepts_enterprise_scope() -> None:
    settings = AppSettings(
        github_username="octocat",
        data_provider=ProviderId.ORGANISATION,
        github_token="test-token",
        github_enterprise="example-enterprise",
    )
    assert settings.github_enterprise == "example-enterprise"


def test_opentelemetry_does_not_require_github_token() -> None:
    settings = AppSettings(
        github_username="octocat",
        data_provider=ProviderId.OPENTELEMETRY,
        otel_ingest_token="long-random-test-token",
        github_token=None,
    )
    assert settings.github_token is None


def test_invalid_provider_is_rejected() -> None:
    with pytest.raises(ValidationError):
        AppSettings(
            github_username="octocat",
            data_provider="unknown",
        )
