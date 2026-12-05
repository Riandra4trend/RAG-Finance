"""Polite, safe HTTP client for crawling official sources.

* identifies itself with an honest User-Agent and honours robots.txt;
* rate-limits requests per host and retries transient failures with backoff;
* streams downloads and aborts beyond the configured size limit;
* only talks to hosts explicitly allowed for the source (also after redirects), which
  prevents a hostile page from steering the crawler to internal addresses (SSRF).
"""

import asyncio
import ipaddress
import logging
import random
import socket
import ssl
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from backend.config.settings import Settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import ProcessingError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


@dataclass
class FetchedResponse:
    url: str
    status_code: int
    content: bytes
    headers: dict[str, str]

    @property
    def text(self) -> str:
        charset = "utf-8"
        content_type = self.headers.get("content-type", "")
        if "charset=" in content_type:
            charset = content_type.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        return self.content.decode(charset, errors="replace")

    def json(self) -> object:
        import json

        return json.loads(self.text)

    @property
    def filename(self) -> str | None:
        disposition = self.headers.get("content-disposition", "")
        for part in disposition.split(";"):
            part = part.strip()
            if part.lower().startswith("filename="):
                return part.split("=", 1)[1].strip("\"' ")
        return None


@lru_cache(maxsize=4)
def build_ssl_context(extra_ca_file: str | None) -> ssl.SSLContext:
    """Strict TLS verification with certifi roots plus optional public intermediates."""
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    if extra_ca_file:
        path = Path(extra_ca_file)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path
        if path.exists():
            context.load_verify_locations(cafile=str(path))
        else:
            logger.warning("extra_ca_file_missing", extra={"path": str(path)})
    return context


class PoliteHttpClient:
    def __init__(
        self,
        settings: Settings,
        *,
        allowed_hosts: set[str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.allowed_hosts = {host.lower() for host in (allowed_hosts or set())}
        self._client = httpx.AsyncClient(
            headers={
                "User-Agent": settings.crawler_user_agent,
                "Accept-Language": "id-ID,id;q=0.9,en;q=0.7",
            },
            timeout=httpx.Timeout(settings.crawler_timeout_seconds, connect=20.0),
            follow_redirects=False,
            transport=transport,
            verify=build_ssl_context(settings.crawler_extra_ca_file),
        )
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self._checked_hosts: set[str] = set()

    async def __aenter__(self) -> "PoliteHttpClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    @property
    def cookies(self) -> httpx.Cookies:
        return self._client.cookies

    async def get(self, url: str, **kwargs: object) -> FetchedResponse:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: object) -> FetchedResponse:
        return await self.request("POST", url, **kwargs)

    async def request(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        max_bytes: int | None = None,
        stage: str = "download",
        allow_statuses: set[int] | None = None,
    ) -> FetchedResponse:
        max_bytes = max_bytes or self.settings.max_download_mb * 1024 * 1024
        attempts = max(1, self.settings.crawler_max_retries)
        last_error: _Retryable | None = None
        for attempt in range(1, attempts + 1):
            try:
                return await self._request_once(
                    method, url, data=data, params=params, headers=headers,
                    max_bytes=max_bytes, stage=stage, allow_statuses=allow_statuses,
                )
            except _Retryable as exc:
                last_error = exc
                if attempt == attempts:
                    break
                delay = min(30.0, (2 ** attempt) + random.uniform(0, 1))
                logger.warning(
                    "http_retry",
                    extra={
                        "url": url, "attempt": attempt, "delay_seconds": round(delay, 1), "error": str(exc),
                        "detail": exc.detail,
                    },
                )
                await asyncio.sleep(delay)
        if last_error is not None:
            logger.warning("http_request_failed", extra={"url": url, "attempts": attempts, "detail": last_error.detail})
        raise ProcessingError(
            messages.CRAWL_REQUEST_FAILED.format(url=url, attempts=attempts, reason=last_error),
            stage=stage,
            code=codes.HTTP_ERROR,
            details={"url": url},
        )

    async def _request_once(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, str] | None,
        params: dict[str, str] | None,
        headers: dict[str, str] | None,
        max_bytes: int,
        stage: str,
        allow_statuses: set[int] | None,
    ) -> FetchedResponse:
        current_url = url
        current_method = method
        current_data = data
        for _ in range(6):  # manual redirect handling so every hop is validated
            await self._ensure_allowed(current_url, stage)
            await self._respect_rate_limit(current_url)
            try:
                async with self._client.stream(
                    current_method, current_url, data=current_data, params=params, headers=headers
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise ProcessingError(
                                messages.CRAWL_REDIRECT_WITHOUT_LOCATION.format(url=current_url), stage=stage
                            )
                        current_url = urljoin(current_url, location)
                        if response.status_code in {301, 302, 303}:
                            current_method, current_data = "GET", None
                        params = None
                        continue
                    if response.status_code in RETRYABLE_STATUS:
                        raise _Retryable(messages.CRAWL_HTTP_STATUS_REASON.format(status=response.status_code))
                    if response.status_code >= 400 and response.status_code not in (allow_statuses or set()):
                        raise ProcessingError(
                            messages.CRAWL_HTTP_STATUS.format(url=current_url, status=response.status_code),
                            stage=stage,
                            code=codes.HTTP_STATUS,
                            details={"url": current_url, "status_code": response.status_code},
                        )
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise ProcessingError(
                            messages.CRAWL_DOWNLOAD_TOO_LARGE.format(url=current_url, limit_mb=max_bytes // 1_048_576),
                            stage=stage,
                            code=codes.FILE_TOO_LARGE,
                        )
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise ProcessingError(
                                messages.CRAWL_DOWNLOAD_EXCEEDED.format(
                                    url=current_url, limit_mb=max_bytes // 1_048_576
                                ),
                                stage=stage,
                                code=codes.FILE_TOO_LARGE,
                            )
                        chunks.append(chunk)
                    return FetchedResponse(
                        url=str(response.url),
                        status_code=response.status_code,
                        content=b"".join(chunks),
                        headers={key.lower(): value for key, value in response.headers.items()},
                    )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise _Retryable(type(exc).__name__, detail=str(exc)) from exc
        raise ProcessingError(messages.CRAWL_TOO_MANY_REDIRECTS.format(url=url), stage=stage, code=codes.REDIRECT_LOOP)

    # -- politeness & safety ------------------------------------------------------------

    async def _respect_rate_limit(self, url: str) -> None:
        host = urlparse(url).netloc.lower()
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            elapsed = time.monotonic() - self._last_request.get(host, 0.0)
            wait = self.settings.crawler_request_delay_seconds - elapsed
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request[host] = time.monotonic()

    async def _ensure_allowed(self, url: str, stage: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ProcessingError(messages.CRAWL_NON_HTTP_URL.format(url=url), stage=stage, code=codes.UNSAFE_URL)
        host = (parsed.hostname or "").lower()
        if self.allowed_hosts and not any(
            host == allowed or host.endswith(f".{allowed}") for allowed in self.allowed_hosts
        ):
            raise ProcessingError(
                messages.CRAWL_HOST_NOT_ALLOWED.format(host=host),
                stage=stage,
                code=codes.HOST_NOT_ALLOWED,
                details={"url": url},
            )
        if host not in self._checked_hosts:
            await asyncio.to_thread(ensure_public_host, host)
            self._checked_hosts.add(host)
        if self.settings.crawler_respect_robots and not await self._robots_allows(url):
            raise ProcessingError(
                messages.CRAWL_ROBOTS_DISALLOWED.format(host=host, path=parsed.path),
                stage=stage,
                code=codes.ROBOTS_DISALLOWED,
            )

    async def _robots_allows(self, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots:
            parser: RobotFileParser | None = None
            try:
                await self._respect_rate_limit(origin)
                response = await self._client.get(f"{origin}/robots.txt", follow_redirects=True)
                if response.status_code == 200 and "text/html" not in response.headers.get("content-type", ""):
                    parser = RobotFileParser()
                    parser.parse(response.text.splitlines())
                elif response.status_code in {401, 403}:
                    parser = RobotFileParser()
                    parser.parse(["User-agent: *", "Disallow: /"])
            except httpx.HTTPError as exc:
                parser = None  # robots unavailable -> allowed, as crawlers conventionally do
                logger.info("robots_unavailable", extra={"origin": origin, "error": f"{type(exc).__name__}: {exc}"})
            self._robots[origin] = parser
        parser = self._robots[origin]
        if parser is None:
            return True
        return parser.can_fetch(self.settings.crawler_user_agent, url)


class _Retryable(Exception):
    """A transient failure: ``str()`` is the short reason recorded for the admin, ``detail`` the
    transport's own words (logs only)."""

    def __init__(self, reason: str, *, detail: str | None = None) -> None:
        super().__init__(reason)
        self.detail = detail


def ensure_public_host(host: str) -> None:
    """Reject hosts that resolve to private, loopback or link-local addresses."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ProcessingError(
            messages.CRAWL_DNS_FAILED.format(host=host), stage="download", code=codes.DNS_ERROR
        ) from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
            raise ProcessingError(
                messages.CRAWL_PRIVATE_HOST.format(host=host), stage="download", code=codes.UNSAFE_URL
            )
