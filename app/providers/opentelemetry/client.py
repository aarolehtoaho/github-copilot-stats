from hashlib import sha256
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
        self._ingest_token_hash = (
            sha256(ingest_token.get_secret_value().encode()).digest()
            if ingest_token and ingest_token.get_secret_value()
            else None
        )
        self._max_retries = max_retries

    def validate_ingest_token(self, provided: str | None) -> None:
        if (
            self._ingest_token_hash is None
            or provided is None
            or not compare_digest(sha256(provided.encode()).digest(), self._ingest_token_hash)
        ):
            raise ProviderError(ProviderErrorCode.AUTHENTICATION)

    async def aclose(self) -> None:
        return None
