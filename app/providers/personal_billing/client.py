import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Self

import httpx
from pydantic import SecretStr

from app.providers.base import ProviderError, ProviderErrorCode

API_VERSION = "2026-03-10"
_MAX_WAIT = 60.0
_USERNAME = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
_REPORT_PATHS = {
    "ai_credit": "ai_credit/usage",
    "premium_request": "premium_request/usage",
    "usage": "usage",
}


def _reject_constant(value: str) -> None:
    raise ValueError("Non-finite JSON number")


class BillingClient:
    def __init__(
        self,
        token: SecretStr,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if (
            not isinstance(token, SecretStr)
            or not re.fullmatch(r"[!-~]+", token.get_secret_value())
            or type(max_retries) is not int
            or not 0 <= max_retries <= 10
            or not callable(sleep)
            or not callable(clock)
        ):
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
        self._client = httpx.AsyncClient(
            base_url="https://api.github.com/",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token.get_secret_value()}",
                "X-GitHub-Api-Version": API_VERSION,
            },
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    @staticmethod
    def _validate_username(username: str) -> None:
        if (
            not isinstance(username, str)
            or not 1 <= len(username) <= 39
            or _USERNAME.fullmatch(username) is None
        ):
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None

    async def get_report(self, username: str, report_type: str, year: int, month: int) -> dict:
        self._validate_username(username)
        if (
            not isinstance(report_type, str)
            or report_type not in _REPORT_PATHS
            or type(year) is not int
            or not 1000 <= year <= 9999
            or type(month) is not int
            or not 1 <= month <= 12
        ):
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        return await self._get(
            f"users/{username}/settings/billing/{_REPORT_PATHS[report_type]}",
            params={"year": year, "month": month},
        )

    async def validate_identity(self, username: str) -> None:
        self._validate_username(username)
        payload = await self._get("user")
        login = payload.get("login")
        if not isinstance(login, str) or not login:
            raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
        if login.casefold() != username.casefold():
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None

    def _retry_delay(self, response: httpx.Response, attempt: int, rate_limited: bool) -> float:
        delays = []
        retry_after = response.headers.get("retry-after")
        if retry_after is not None:
            try:
                seconds = Decimal(retry_after)
            except InvalidOperation:
                try:
                    date = parsedate_to_datetime(retry_after)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=UTC)
                    seconds = Decimal(str((date - self._clock()).total_seconds()))
                except (ValueError, TypeError, OverflowError):
                    seconds = Decimal("NaN")
            if seconds.is_finite():
                delays.append(max(Decimal(0), seconds))
        reset = response.headers.get("x-ratelimit-reset")
        if reset is not None:
            try:
                seconds = Decimal(reset) - Decimal(str(self._clock().timestamp()))
                if seconds.is_finite():
                    delays.append(max(Decimal(0), seconds))
            except InvalidOperation:
                pass
        # Secondary limits without a usable deadline require at least a minute.
        backoff = min(2 ** min(attempt, 6), _MAX_WAIT)
        delay = (
            max([Decimal(str(backoff)), *delays])
            if delays
            else (Decimal(str(_MAX_WAIT if rate_limited else backoff)))
        )
        if delay > _MAX_WAIT:
            raise ProviderError(ProviderErrorCode.RATE_LIMITED) from None
        return float(delay)

    async def _get(self, path: str, *, params: Mapping[str, str | int] | None = None) -> dict:
        if self._client.is_closed:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        for attempt in range(self._max_retries + 1):
            try:
                response = await self._client.get(path, params=params)
            except (httpx.ConnectError, httpx.TimeoutException):
                if attempt == self._max_retries:
                    raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None
                await self._sleep(min(2 ** min(attempt, 6), _MAX_WAIT))
                continue
            except httpx.HTTPError:
                raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None

            status = response.status_code
            if 200 <= status < 300:
                try:
                    payload = json.loads(
                        response.content,
                        parse_float=Decimal,
                        parse_int=int,
                        parse_constant=_reject_constant,
                    )
                except (ValueError, UnicodeError, RecursionError, InvalidOperation):
                    raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
                if not isinstance(payload, dict):
                    raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
                return payload

            rate_limited = status == 429 or (
                status == 403
                and (
                    response.headers.get("x-ratelimit-remaining") == "0"
                    or "retry-after" in response.headers
                )
            )
            if rate_limited or 500 <= status < 600:
                code = (
                    ProviderErrorCode.RATE_LIMITED
                    if rate_limited
                    else ProviderErrorCode.SOURCE_UNAVAILABLE
                )
                if attempt == self._max_retries:
                    raise ProviderError(code) from None
                await self._sleep(self._retry_delay(response, attempt, rate_limited))
                continue
            code = {
                401: ProviderErrorCode.AUTHENTICATION,
                403: ProviderErrorCode.PERMISSION,
                404: ProviderErrorCode.UNSUPPORTED,
            }.get(status, ProviderErrorCode.INVALID_PAYLOAD)
            raise ProviderError(code) from None
        raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        if self._client.is_closed:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.aclose()
