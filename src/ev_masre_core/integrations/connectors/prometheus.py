"""Read-only Prometheus HTTP API connector (``/api/v1/query``, ``/api/v1/query_range``)."""

from __future__ import annotations

import base64
import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.contracts import (
    ConnectionTestResult,
    ConnectionTestStatus,
    IntegrationContext,
    NormalizedMetricSample,
    ProviderCapability,
    ProviderDescriptor,
)
from ev_masre_core.integrations.http_client import ConnectorError, ResilientConnectorHttpClient
from ev_masre_core.integrations.permissions import (
    ReadPermission,
    check_read_permission,
    validate_service_in_scope,
)

PROMETHEUS_DESCRIPTOR = ProviderDescriptor(
    provider_type="prometheus",
    display_name="Prometheus",
    description="Read-only Prometheus HTTP API metrics connector.",
    capabilities=[
        ProviderCapability.CONNECTION_TEST,
        ProviderCapability.METRICS_QUERY,
        ProviderCapability.RESOURCE_METADATA,
    ],
    supported_auth_types=["none", "bearer_token", "basic_auth"],
    required_read_permissions=[ReadPermission.METRICS_READ.value],
)

_METRIC_NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_MAX_SERIES = 200
_MAX_SAMPLES = 5000


def _auth_headers(credentials: dict[str, Any]) -> dict[str, str]:
    token = credentials.get("bearer_token")
    if isinstance(token, str) and token.strip():
        return {"Authorization": f"Bearer {token.strip()}"}
    username = credentials.get("username")
    password = credentials.get("password")
    if isinstance(username, str) and isinstance(password, str) and username:
        encoded = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        return {"Authorization": f"Basic {encoded}"}
    return {}


def _map_error_status(code: str) -> ConnectionTestStatus:
    mapping = {
        "auth_failure": ConnectionTestStatus.AUTH_FAILURE,
        "permission_failure": ConnectionTestStatus.PERMISSION_FAILURE,
        "connector_timeout": ConnectionTestStatus.TIMEOUT,
        "connector_unreachable": ConnectionTestStatus.UNREACHABLE,
        "provider_unavailable": ConnectionTestStatus.PROVIDER_UNAVAILABLE,
        "rate_limited": ConnectionTestStatus.PROVIDER_UNAVAILABLE,
    }
    return mapping.get(code, ConnectionTestStatus.PROVIDER_UNAVAILABLE)


class PrometheusConnector:
    """Strictly read-only Prometheus connector enforcing service scoping."""

    provider_type = "prometheus"
    capabilities = frozenset(PROMETHEUS_DESCRIPTOR.capabilities)

    def __init__(
        self,
        context: IntegrationContext,
        credentials: dict[str, Any],
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize Prometheus connector using shared resilient HTTP client."""
        self._context = context
        self._service_label = str(context.config.get("service_label", "service"))
        self._http = ResilientConnectorHttpClient(
            base_url=context.endpoint_url,
            settings=settings,
            headers=_auth_headers(credentials),
            transport=transport,
        )

    def _build_scoped_query(self, metric_name: str, service: str) -> str:
        if not _METRIC_NAME_RE.fullmatch(metric_name.strip()):
            raise ConnectorError(
                "Invalid metric name for Prometheus query.",
                code="invalid_query",
                status_code=400,
            )
        safe_service = service.replace("\\", "").replace('"', "")
        return f'{metric_name.strip()}{{{self._service_label}="{safe_service}"}}'

    async def test_connection(self) -> ConnectionTestResult:
        """Run a bounded instant read probe (``GET /api/v1/query?query=1``)."""
        start = time.perf_counter()
        try:
            payload = await self._http.get_json("/api/v1/query", params={"query": "1"})
        except ConnectorError as exc:
            return ConnectionTestResult(
                status=_map_error_status(exc.code),
                message=exc.message,
                checked_at=datetime.now(tz=UTC),
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
        if not isinstance(payload, dict) or payload.get("status") != "success":
            return ConnectionTestResult(
                status=ConnectionTestStatus.PROVIDER_UNAVAILABLE,
                message="Prometheus returned an unexpected response envelope.",
                checked_at=datetime.now(tz=UTC),
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
        return ConnectionTestResult(
            status=ConnectionTestStatus.VERIFIED,
            message="Prometheus read-only query verified.",
            checked_at=datetime.now(tz=UTC),
            latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            verified_capabilities=[
                ProviderCapability.CONNECTION_TEST,
                ProviderCapability.METRICS_QUERY,
            ],
        )

    async def query_range(
        self,
        *,
        metric_name: str,
        service: str,
        start: datetime,
        end: datetime,
        step_seconds: int = 60,
    ) -> list[NormalizedMetricSample]:
        """Execute a scoped read-only range query and return normalized samples."""
        check_read_permission(self._context.permissions_scope, ReadPermission.METRICS_READ)
        validate_service_in_scope(self._context.scoped_resources, service)
        if end <= start or step_seconds < 1:
            raise ConnectorError(
                "Invalid time window or step.", code="invalid_query", status_code=400
            )

        promql = self._build_scoped_query(metric_name, service)
        payload = await self._http.get_json(
            "/api/v1/query_range",
            params={
                "query": promql,
                "start": start.timestamp(),
                "end": end.timestamp(),
                "step": f"{step_seconds}s",
            },
        )
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise ConnectorError(
                "Malformed Prometheus query_range response.", code="malformed_response"
            )

        results = payload.get("data", {}).get("result", [])
        if not isinstance(results, list):
            raise ConnectorError("Malformed Prometheus result list.", code="malformed_response")

        samples: list[NormalizedMetricSample] = []
        for series in results[:_MAX_SERIES]:
            labels = {str(k): str(v) for k, v in dict(series.get("metric", {})).items()}
            for point in series.get("values", []):
                if len(samples) >= _MAX_SAMPLES:
                    return samples
                if not isinstance(point, list) or len(point) != 2:
                    continue
                ts = datetime.fromtimestamp(float(point[0]), tz=UTC)
                samples.append(
                    NormalizedMetricSample(
                        provider="prometheus",
                        metric_name=metric_name,
                        service=service,
                        timestamp=ts,
                        value=float(point[1]),
                        labels=labels,
                        provenance_ref=f"prometheus:{self._context.integration_id}:{metric_name}",
                    )
                )
        return samples

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._http.aclose()


def build_prometheus_connector(
    context: IntegrationContext,
    credentials: dict[str, Any],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PrometheusConnector:
    """Factory function registered in :class:`ProviderRegistry`."""
    return PrometheusConnector(context, credentials, settings, transport=transport)
