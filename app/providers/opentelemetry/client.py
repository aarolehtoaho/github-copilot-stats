from hmac import compare_digest

from pydantic import SecretStr

from app.providers.base import ProviderError, ProviderErrorCode


class OpenTelemetryClient:
    """Validates ingestion credentials for OpenTelemetry event push.

    Events are pushed to an ingestion endpoint; this client owns the
    shared ingest token and authenticates each push. It makes no outbound
    API calls.
    """

    def __init__(self, ingest_token: SecretStr | None, max_retries: int = 0) -> None:
        self._ingest_token = ingest_token
        self._max_retries = max_retries

    def validate_ingest_token(self, provided: str | None) -> None:
        expected = self._ingest_token.get_secret_value() if self._ingest_token else None
        if (
            not expected
            or provided is None
            or not compare_digest(provided.encode(), expected.encode())
        ):
            raise ProviderError(ProviderErrorCode.AUTHENTICATION)

    async def aclose(self) -> None:
        return None
