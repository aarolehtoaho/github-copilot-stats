import ipaddress
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.personal_billing.client import BillingClient, _reject_constant

API_VERSION = "2026-03-10"
MAX_REPORT_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 256 * 1024
MAX_LINKS = 32
_TARGET = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")


def validate_target(scope: str, target: str) -> None:
    if (
        scope not in {"organisation", "enterprise"}
        or not isinstance(target, str)
        or not 1 <= len(target) <= 100
        or _TARGET.fullmatch(target) is None
    ):
        raise ProviderError(ProviderErrorCode.CONFIGURATION) from None


def parse_day(value: object) -> date:
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError("Invalid day")
    return date.fromisoformat(value)


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


class _ExpiredDownload(Exception):
    pass


class _DownloadTransport(httpx.AsyncBaseTransport):
    def __init__(self, transport: httpx.AsyncBaseTransport | None) -> None:
        self._transport = transport or httpx.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            return await self._transport.handle_async_request(request)
        finally:
            # HTTPX logs request.url after dispatch. Strip signed path/query before that log.
            request.url = request.url.copy_with(path="/", query=None)

    async def aclose(self) -> None:
        await self._transport.aclose()


class OrganisationClient:
    def __init__(
        self,
        token: SecretStr,
        *,
        download_allowed_hosts: tuple[str, ...],
        transport: httpx.AsyncBaseTransport | None = None,
        download_transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 2,
    ) -> None:
        if not isinstance(download_allowed_hosts, tuple) or any(
            not isinstance(host, str)
            or not host
            or host != host.lower()
            or re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", host) is None
            for host in download_allowed_hosts
        ):
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        self._api = BillingClient(token, transport=transport, max_retries=max_retries)
        self._allowed_hosts = frozenset(download_allowed_hosts)
        self._downloads = httpx.AsyncClient(
            transport=_DownloadTransport(download_transport),
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(30.0, connect=10.0),
        )

    def _validate_link(self, link: object) -> str:
        try:
            if not isinstance(link, str) or any(ord(char) <= 32 for char in link):
                raise ValueError
            parts = urlsplit(link)
            host = parts.hostname
            if (
                parts.scheme != "https"
                or parts.username is not None
                or parts.password is not None
                or "#" in link
                or parts.port not in {None, 443}
                or host is None
                or host not in self._allowed_hosts
                or host == "localhost"
                or host.endswith(".localhost")
                or host == "localhost.localdomain"
                or "\\" in link
            ):
                raise ValueError
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                address = None
            if address is not None and not address.is_global:
                raise ValueError
            if address is None and re.fullmatch(
                r"(?:[0-9]+|0x[0-9a-f]+)(?:\.(?:[0-9]+|0x[0-9a-f]+)){0,3}", host
            ):
                # Resolvers may accept abbreviated/octal/hex IPv4 forms as private literals.
                raise ValueError
        except (ValueError, TypeError):
            raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
        return link

    @staticmethod
    def _line(line: bytes) -> dict:
        if not line or len(line) > MAX_LINE_BYTES:
            raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
        try:
            row = json.loads(
                line.decode("utf-8"),
                parse_int=int,
                parse_float=Decimal,
                parse_constant=_reject_constant,
                object_pairs_hook=_unique_object,
            )
            if not isinstance(row, dict):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError, InvalidOperation):
            raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
        return row

    async def _download(self, link: str, budget: list[int]) -> list[dict]:
        for attempt in range(self._api._max_retries + 1):
            try:
                async with self._downloads.stream("GET", link) as response:
                    if response.status_code in {403, 404, 410}:
                        raise _ExpiredDownload from None
                    transient = response.status_code == 429 or response.status_code >= 500
                    if transient:
                        code = (
                            ProviderErrorCode.RATE_LIMITED
                            if response.status_code == 429
                            else ProviderErrorCode.SOURCE_UNAVAILABLE
                        )
                        if attempt == self._api._max_retries:
                            raise ProviderError(code) from None
                        delay = self._api._retry_delay(
                            response, attempt, response.status_code == 429
                        )
                    elif response.status_code != 200:
                        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
                    else:
                        rows = []
                        pending = bytearray()
                        received = 0
                        async for chunk in response.aiter_bytes():
                            received += len(chunk)
                            budget[0] += len(chunk)
                            if budget[0] > MAX_REPORT_BYTES:
                                raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
                            pending.extend(chunk)
                            while (newline := pending.find(b"\n")) != -1:
                                rows.append(self._line(bytes(pending[:newline])))
                                del pending[: newline + 1]
                            if len(pending) > MAX_LINE_BYTES:
                                raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
                        if pending:
                            rows.append(self._line(bytes(pending)))
                        length = response.headers.get("content-length")
                        if length is not None and "content-encoding" not in response.headers:
                            try:
                                if int(length) != received:
                                    raise ValueError
                            except ValueError:
                                raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
                        return rows
            except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                if attempt == self._api._max_retries:
                    raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None
                delay = min(2**attempt, 60)
            except httpx.HTTPError:
                raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None
            await self._api._sleep(delay)
        raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None

    async def get_report(self, scope: str, target: str, day: date | None = None) -> dict:
        validate_target(scope, target)
        if day is not None and type(day) is not date:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        prefix = "orgs" if scope == "organisation" else "enterprises"
        report = "users-1-day" if day is not None else "users-28-day/latest"
        path = f"{prefix}/{target}/copilot/metrics/reports/{report}"
        budget = [0]
        for refresh in range(2):
            # BillingClient owns fixed-origin API headers, version, retries and error mapping.
            metadata = await self._api._get(path, params={"day": day.isoformat()} if day else None)
            try:
                if day is not None:
                    start = end = parse_day(metadata["report_day"])
                    if start != day:
                        raise ValueError
                else:
                    start = parse_day(metadata["report_start_day"])
                    end = parse_day(metadata["report_end_day"])
                    if not 0 <= (end - start).days <= 27:
                        raise ValueError
                links = metadata["download_links"]
                if not isinstance(links, list) or len(links) > MAX_LINKS:
                    raise ValueError
                links = [self._validate_link(link) for link in links]
                if len(set(links)) != len(links):
                    raise ValueError
            except (KeyError, ValueError, TypeError):
                raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
            try:
                records = []
                for link in links:
                    records.extend(await self._download(link, budget))
                return {"report_start_day": start, "report_end_day": end, "records": records}
            except _ExpiredDownload:
                if refresh:
                    raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None
        raise ProviderError(ProviderErrorCode.SOURCE_UNAVAILABLE) from None

    async def aclose(self) -> None:
        await self._downloads.aclose()
        await self._api.aclose()
