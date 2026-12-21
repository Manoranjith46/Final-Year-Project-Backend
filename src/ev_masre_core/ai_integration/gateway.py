"""Private HTTP AI Gateway and service-to-service authentication boundary."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import ValidationError

from ev_masre_core.ai_integration.contracts import (
    CONTRACT_VERSION,
    CoreIncidentPayload,
    CoreInvestigationResponse,
)
from ev_masre_core.config.settings import Settings
from ev_masre_core.shared.errors import (
    AppError,
    DependencyUnavailableError,
)


class AIGatewayError(AppError):
    """Normalized error raised when communicating with the private AI service."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ai_service_error",
        status_code: int = 502,
        retryable: bool = False,
        ambiguous: bool = False,
    ) -> None:
        """Store failure classification without exposing credentials or payloads."""
        super().__init__(message, code=code, status_code=status_code)
        self.retryable = retryable
        self.ambiguous = ambiguous


@dataclass(frozen=True, slots=True)
class AIGatewayResult:
    """Validated AI response paired with measured Core transport latency."""

    response: CoreInvestigationResponse
    transport_duration_ms: float
    contract_version: str


@runtime_checkable
class AIGatewayProtocol(Protocol):
    """Core boundary protocol for invoking the independent AI service."""

    async def investigate(
        self,
        payload: CoreIncidentPayload,
        *,
        correlation_id: str,
        idempotency_key: str,
    ) -> AIGatewayResult:
        """Submit an investigation request over the private service boundary."""

    async def check_health(self) -> dict[str, Any]:
        """Probe ``/internal/v1/health``."""

    async def check_readiness(self) -> dict[str, Any]:
        """Probe ``/internal/v1/readiness``."""

    async def aclose(self) -> None:
        """Release underlying HTTP connection pool resources."""


class HttpAIGateway:
    """Async private HTTP client targeting ``/internal/v1`` on the AI service.

    Security & reliability properties:
    - Uses a dedicated service-to-service Bearer token (never forwards user JWTs).
    - Rejects unconfigured or user-supplied arbitrary destination URLs.
    - Never disables TLS certificate verification.
    - Bounds response payload size before JSON parsing.
    - Marks HTTP timeouts as ``ambiguous=True`` so callers reconcile status
      before resubmitting a potentially completed LLM invocation.
    """

    def __init__(
        self,
        *,
        base_url: str,
        service_token: str,
        contract_version: str = CONTRACT_VERSION,
        timeout_seconds: float = 45.0,
        max_response_bytes: int = 5_242_880,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize the private HTTP client without performing network I/O."""
        cleaned = base_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("AI service base_url must start with http:// or https://.")
        self._base_url = cleaned
        self._service_token = service_token.strip()
        self._contract_version = contract_version
        self._timeout_seconds = max(1.0, timeout_seconds)
        self._max_response_bytes = max(1024, max_response_bytes)
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(self._timeout_seconds, connect=min(5.0, self._timeout_seconds)),
            verify=True,
            transport=transport,
        )

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> HttpAIGateway | None:
        """Return configured gateway or ``None`` if ``AI_SERVICE_URL`` is unset."""
        if not settings.ai_service_url:
            return None
        return cls(
            base_url=settings.ai_service_url,
            service_token=settings.ai_service_token.get_secret_value(),
            contract_version=settings.ai_service_contract_version,
            timeout_seconds=settings.ai_service_timeout_seconds,
            max_response_bytes=settings.ai_service_max_response_bytes,
            transport=transport,
        )

    def _auth_headers(
        self,
        *,
        correlation_id: str,
        idempotency_key: str | None = None,
    ) -> dict[str, str]:
        headers = {
            "X-Correlation-ID": correlation_id,
            "X-Contract-Version": self._contract_version,
            "Accept": "application/json",
        }
        if self._service_token:
            headers["Authorization"] = f"Bearer {self._service_token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def investigate(
        self,
        payload: CoreIncidentPayload,
        *,
        correlation_id: str,
        idempotency_key: str,
    ) -> AIGatewayResult:
        """POST ``/internal/v1/investigations`` and strictly validate the response."""
        started = time.perf_counter()
        headers = self._auth_headers(correlation_id=correlation_id, idempotency_key=idempotency_key)
        try:
            resp = await self._client.post(
                "/internal/v1/investigations",
                json=payload.model_dump(mode="json"),
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            # Ambiguous outcome — caller MUST reconcile before blind resubmission.
            raise AIGatewayError(
                "AI service investigation request timed out.",
                code="ai_service_timeout",
                status_code=504,
                retryable=False,
                ambiguous=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(
                "AI service is unavailable.",
                code="ai_service_unavailable",
                details={"error_type": type(exc).__name__},
            ) from exc

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if len(resp.content) > self._max_response_bytes:
            raise AIGatewayError(
                "AI service response exceeded maximum allowed size.",
                code="ai_response_too_large",
                status_code=502,
            )
        if resp.status_code in {401, 403}:
            raise AIGatewayError(
                "AI service rejected service-to-service authentication.",
                code="ai_auth_failed",
                status_code=502,
            )
        if resp.status_code == 429:
            raise AIGatewayError(
                "AI service rate limit exceeded.",
                code="ai_rate_limited",
                status_code=503,
                retryable=True,
            )
        if resp.status_code >= 500:
            raise AIGatewayError(
                f"AI service returned server error ({resp.status_code}).",
                code="ai_service_5xx",
                status_code=502,
                retryable=True,
            )
        if resp.status_code >= 400:
            raise AIGatewayError(
                f"AI service rejected investigation request ({resp.status_code}).",
                code="ai_request_rejected",
                status_code=422,
            )

        try:
            body = resp.json()
            validated = CoreInvestigationResponse.model_validate(body)
        except (ValueError, ValidationError) as exc:
            raise AIGatewayError(
                "AI service returned an invalid CoreInvestigationResponse.",
                code="ai_invalid_response",
                status_code=502,
            ) from exc

        return AIGatewayResult(
            response=validated,
            transport_duration_ms=round(elapsed_ms, 2),
            contract_version=resp.headers.get("X-Contract-Version", self._contract_version),
        )

    async def check_health(self) -> dict[str, Any]:
        """Probe ``/internal/v1/health``."""
        return await self._probe("/internal/v1/health")

    async def check_readiness(self) -> dict[str, Any]:
        """Probe ``/internal/v1/readiness``."""
        return await self._probe("/internal/v1/readiness")

    async def _probe(self, path: str) -> dict[str, Any]:
        try:
            resp = await self._client.get(path, headers=self._auth_headers(correlation_id="probe"))
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {"status": "ok"}
        except Exception as exc:
            raise DependencyUnavailableError(
                f"AI service probe failed: {path}",
                code="ai_service_unavailable",
                details={"error_type": type(exc).__name__},
            ) from exc

    async def aclose(self) -> None:
        """Close underlying async HTTP client pool."""
        await self._client.aclose()


__all__ = [
    "AIGatewayError",
    "AIGatewayProtocol",
    "AIGatewayResult",
    "HttpAIGateway",
]
