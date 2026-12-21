"""Read-only Grafana Loki HTTP API connector (``/loki/api/v1/query_range``)."""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.contracts import (
    ConnectionTestResult,
    ConnectionTestStatus,
    IntegrationContext,
    NormalizedLogEntry,
    ProviderCapability,
    ProviderDescriptor,
)
from ev_masre_core.integrations.http_client import ConnectorError, ResilientConnectorHttpClient
from ev_masre_core.integrations.permissions import (
    ReadPermission,
    check_read_permission,
    validate_service_in_scope,
)
from ev_masre_core.observability.logging import scrub_secrets

LOKI_DESCRIPTOR = ProviderDescriptor(
    provider_type="loki",
    display_name="Grafana Loki",
    description="Read-only Grafana Loki HTTP API log connector.",
    capabilities=[
        ProviderCapability.CONNECTION_TEST,
        ProviderCapability.LOGS_QUERY,
    ],
    supported_auth_types=["none", "bearer_token", "basic_auth"],
    required_read_permissions=[ReadPermission.LOGS_READ.value],
)

_MAX_ENTRIES = 1000


def _loki_headers(context: IntegrationContext, credentials: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    token = credentials.get("bearer_token")
    if isinstance(token, str) and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    elif credentials.get("username") and credentials.get("password"):
        raw = f"{credentials['username']}:{credentials['password']}".encode()
        headers["Authorization"] = f"Basic {base64.b64encode(raw).decode('ascii')}"
    # Tenant derived strictly from registered integration config (never caller input).
    tenant_id = context.config.get("tenant_id")
    if isinstance(tenant_id, str) and tenant_id.strip():
        headers["X-Scope-OrgID"] = tenant_id.strip()
    return headers


def _map_status(code: str) -> ConnectionTestStatus:
    return {
        "auth_failure": ConnectionTestStatus.AUTH_FAILURE,
        "permission_failure": ConnectionTestStatus.PERMISSION_FAILURE,
        "connector_timeout": ConnectionTestStatus.TIMEOUT,
        "connector_unreachable": ConnectionTestStatus.UNREACHABLE,
    }.get(code, ConnectionTestStatus.PROVIDER_UNAVAILABLE)


class LokiConnector:
    """Strictly read-only Loki connector with secret scrubbing and tenant scoping."""

    provider_type = "loki"
    capabilities = frozenset(LOKI_DESCRIPTOR.capabilities)

    def __init__(
        self,
        context: IntegrationContext,
        credentials: dict[str, Any],
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize Loki connector."""
        self._context = context
        self._service_label = str(context.config.get("service_label", "service"))
        self._http = ResilientConnectorHttpClient(
            base_url=context.endpoint_url,
            settings=settings,
            headers=_loki_headers(context, credentials),
            transport=transport,
        )

    async def test_connection(self) -> ConnectionTestResult:
        """Verify Loki readiness via read-only ``GET /loki/api/v1/labels``."""
        start = time.perf_counter()
        try:
            payload = await self._http.get_json("/loki/api/v1/labels")
        except ConnectorError as exc:
            return ConnectionTestResult(
                status=_map_status(exc.code),
                message=exc.message,
                checked_at=datetime.now(tz=UTC),
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
        if not isinstance(payload, dict) or payload.get("status") != "success":
            return ConnectionTestResult(
                status=ConnectionTestStatus.PROVIDER_UNAVAILABLE,
                message="Loki returned an unexpected response envelope.",
                checked_at=datetime.now(tz=UTC),
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
        return ConnectionTestResult(
            status=ConnectionTestStatus.VERIFIED,
            message="Loki read-only query verified.",
            checked_at=datetime.now(tz=UTC),
            latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            verified_capabilities=[
                ProviderCapability.CONNECTION_TEST,
                ProviderCapability.LOGS_QUERY,
            ],
        )

    async def query_logs(
        self,
        *,
        service: str,
        start: datetime,
        end: datetime,
        limit: int = 200,
    ) -> list[NormalizedLogEntry]:
        """Retrieve bounded, secret-scrubbed logs scoped strictly to ``service``."""
        check_read_permission(self._context.permissions_scope, ReadPermission.LOGS_READ)
        validate_service_in_scope(self._context.scoped_resources, service)
        if end <= start:
            raise ConnectorError(
                "Invalid log query time window.", code="invalid_query", status_code=400
            )
        bounded_limit = max(1, min(limit, _MAX_ENTRIES))
        safe_service = service.replace("\\", "").replace('"', "")
        logql = f'{{{self._service_label}="{safe_service}"}}'

        payload = await self._http.get_json(
            "/loki/api/v1/query_range",
            params={
                "query": logql,
                "start": int(start.timestamp() * 1_000_000_000),
                "end": int(end.timestamp() * 1_000_000_000),
                "limit": bounded_limit,
                "direction": "forward",
            },
        )
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise ConnectorError("Malformed Loki response.", code="malformed_response")

        streams = payload.get("data", {}).get("result", [])
        if not isinstance(streams, list):
            raise ConnectorError("Malformed Loki streams list.", code="malformed_response")

        entries: list[NormalizedLogEntry] = []
        for stream in streams:
            labels = {str(k): str(v) for k, v in dict(stream.get("stream", {})).items()}
            for item in stream.get("values", []):
                if len(entries) >= bounded_limit:
                    return entries
                if not isinstance(item, list) or len(item) != 2:
                    continue
                ts = datetime.fromtimestamp(int(item[0]) / 1_000_000_000, tz=UTC)
                entries.append(
                    NormalizedLogEntry(
                        provider="loki",
                        service=service,
                        timestamp=ts,
                        level=labels.get("level"),
                        message=scrub_secrets(str(item[1])),
                        labels=labels,
                        provenance_ref=f"loki:{self._context.integration_id}:{service}",
                    )
                )
        return entries

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._http.aclose()


def build_loki_connector(
    context: IntegrationContext,
    credentials: dict[str, Any],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LokiConnector:
    """Factory function registered in :class:`ProviderRegistry`."""
    return LokiConnector(context, credentials, settings, transport=transport)
