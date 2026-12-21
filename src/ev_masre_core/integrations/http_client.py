"""Shared resilient async HTTP client for read-only operational connectors."""

from __future__ import annotations

import asyncio
import random
from typing import Any

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.observability.logging import scrub_secrets
from ev_masre_core.shared.errors import AppError

_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})


class ConnectorError(AppError):
    """Normalized error emitted by external operational connectors."""

    default_status_code = 502
    default_code = "connector_error"

    def __init__(
        self,
        message: str,
        *,
        code: str = "connector_error",
        status_code: int = 502,
        retryable: bool = False,
    ) -> None:
        """Initialize a secret-scrubbed connector error."""
        super().__init__(scrub_secrets(message), code=code, status_code=status_code)
        self.retryable = retryable


class ResilientConnectorHttpClient:
    """Async HTTP GET client with timeouts, retries, size caps, and no redirects."""

    def __init__(
        self,
        *,
        base_url: str,
        settings: Settings,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize pooled client without issuing network requests."""
        self._base_url = base_url.rstrip("/")
        self._settings = settings
        self._semaphore = asyncio.Semaphore(settings.connector_max_concurrency)
        timeout = httpx.Timeout(
            connect=settings.connector_connect_timeout_seconds,
            read=settings.connector_read_timeout_seconds,
            write=settings.connector_read_timeout_seconds,
            pool=settings.connector_connect_timeout_seconds,
        )
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers or {},
            timeout=timeout,
            follow_redirects=False,
            verify=True,
            transport=transport,
        )

    async def get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """Execute a bounded read-only GET and parse JSON safely."""
        max_attempts = self._settings.connector_max_retries + 1
        last_error: ConnectorError | None = None

        for attempt in range(max_attempts):
            try:
                async with self._semaphore:
                    response = await self._client.get(path, params=params, headers=extra_headers)
            except asyncio.CancelledError:
                raise
            except httpx.TimeoutException as exc:
                last_error = ConnectorError(
                    "Connector request timed out.",
                    code="connector_timeout",
                    status_code=504,
                    retryable=True,
                )
                if attempt + 1 >= max_attempts:
                    raise last_error from exc
                await self._backoff(attempt, retry_after=None)
                continue
            except httpx.TransportError as exc:
                last_error = ConnectorError(
                    "Connector endpoint is unreachable.",
                    code="connector_unreachable",
                    status_code=502,
                    retryable=True,
                )
                if attempt + 1 >= max_attempts:
                    raise last_error from exc
                await self._backoff(attempt, retry_after=None)
                continue

            # Redirects disabled so credentials never leak to another host.
            if 300 <= response.status_code < 400:
                raise ConnectorError(
                    "Connector returned a disallowed redirect.",
                    code="connector_redirect_blocked",
                    status_code=502,
                    retryable=False,
                )

            if response.status_code in {401}:
                raise ConnectorError(
                    "Provider authentication failed.",
                    code="auth_failure",
                    status_code=502,
                    retryable=False,
                )
            if response.status_code in {403}:
                raise ConnectorError(
                    "Provider denied access (insufficient permissions).",
                    code="permission_failure",
                    status_code=502,
                    retryable=False,
                )
            if response.status_code in _RETRYABLE_STATUS:
                retry_after = self._parse_retry_after(response.headers.get("retry-after"))
                last_error = ConnectorError(
                    f"Provider returned transient HTTP {response.status_code}.",
                    code="rate_limited" if response.status_code == 429 else "provider_unavailable",
                    status_code=503,
                    retryable=True,
                )
                if attempt + 1 >= max_attempts:
                    raise last_error
                await self._backoff(attempt, retry_after=retry_after)
                continue
            if response.status_code >= 400:
                raise ConnectorError(
                    f"Provider rejected request with HTTP {response.status_code}.",
                    code="provider_request_error",
                    status_code=502,
                    retryable=False,
                )

            if len(response.content) > self._settings.connector_max_response_bytes:
                raise ConnectorError(
                    "Provider response exceeded configured byte limit.",
                    code="response_too_large",
                    status_code=502,
                    retryable=False,
                )
            try:
                return response.json()
            except ValueError as exc:
                raise ConnectorError(
                    "Provider returned malformed JSON.",
                    code="malformed_response",
                    status_code=502,
                    retryable=False,
                ) from exc

        raise last_error or ConnectorError("Connector request failed.")

    @staticmethod
    def _parse_retry_after(raw: str | None) -> float | None:
        if not raw:
            return None
        try:
            return min(max(float(raw.strip()), 0.0), 10.0)
        except ValueError:
            return None

    @staticmethod
    async def _backoff(attempt: int, *, retry_after: float | None) -> None:
        if retry_after is not None:
            await asyncio.sleep(retry_after)
            return
        base = min(0.5 * (2**attempt), 4.0)
        jitter = random.uniform(0.0, base * 0.25)  # noqa: S311
        await asyncio.sleep(base + jitter)

    async def aclose(self) -> None:
        """Close the underlying HTTPX connection pool idempotently."""
        await self._client.aclose()

    async def __aenter__(self) -> ResilientConnectorHttpClient:
        """Enter async context manager."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        """Release HTTP pool on exit."""
        await self.aclose()
