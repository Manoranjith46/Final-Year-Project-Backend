"""Telemetry retrieval service reusing Phase 5 read-only connectors."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.connectors.loki import LokiConnector
from ev_masre_core.integrations.connectors.prometheus import PrometheusConnector
from ev_masre_core.integrations.contracts import IntegrationContext
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.integrations.http_client import ConnectorError
from ev_masre_core.integrations.permissions import (
    ReadPermission,
    check_read_permission,
    validate_service_in_scope,
)
from ev_masre_core.observability.normalization import DataAvailability, NormalizedObservation
from ev_masre_core.persistence.models.integrations import Integration
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ValidationAppError
from ev_masre_core.telemetry.schemas import ServiceHealthResponse, TelemetryQueryResponse

MAX_TELEMETRY_WINDOW_SECONDS = 86400 * 7


def _validate_window(start: datetime, end: datetime) -> None:
    if start.tzinfo is None or end.tzinfo is None:
        raise ValidationAppError("Timestamps must be timezone-aware (UTC).")
    if end <= start:
        raise ValidationAppError("end must be strictly after start.")
    if (end - start).total_seconds() > MAX_TELEMETRY_WINDOW_SECONDS:
        raise ValidationAppError("Requested telemetry time window exceeds 7-day maximum.")


class TelemetryService:
    """Queries Phase 5 connectors without fabricating unavailable observations."""

    def __init__(
        self,
        *,
        settings: Settings,
        cipher: CredentialCipher,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize service with shared settings and credential cipher."""
        self._settings = settings
        self._cipher = cipher
        self._transport = transport

    async def _resolve_credentials(
        self, uow: UnitOfWork, integration: Integration
    ) -> dict[str, Any]:
        row = await uow.integration_credentials.get_latest(
            workspace_id=integration.workspace_id,
            integration_id=integration.id,
        )
        if row is None:
            return {}
        return self._cipher.decrypt(
            workspace_id=integration.workspace_id,
            integration_id=integration.id,
            key_version=row.key_version,
            ciphertext=row.ciphertext,
            nonce=row.nonce,
            aad_hash=row.aad_hash,
        )

    def _build_context(self, integration: Integration) -> IntegrationContext:
        return IntegrationContext(
            workspace_id=integration.workspace_id,
            integration_id=integration.id,
            project_id=integration.project_id,
            provider_type=integration.provider_type,
            endpoint_url=integration.endpoint_url or "",
            config=integration.config,
            permissions_scope=integration.permissions_scope,
            scoped_resources=integration.scoped_resources,
        )

    async def query_metrics(
        self,
        uow: UnitOfWork,
        *,
        integration: Integration,
        metric_name: str,
        service: str,
        start: datetime,
        end: datetime,
        step_seconds: int = 60,
    ) -> TelemetryQueryResponse:
        """Query scoped metrics via PrometheusConnector."""
        _validate_window(start, end)
        if integration.provider_type != "prometheus":
            return TelemetryQueryResponse(
                availability=DataAvailability.UNSUPPORTED_CAPABILITY,
                provider=integration.provider_type,
                service=service,
                window_start=start,
                window_end=end,
                message="Selected integration does not support metrics queries.",
            )
        check_read_permission(integration.permissions_scope, ReadPermission.METRICS_READ)
        validate_service_in_scope(integration.scoped_resources, service)
        creds = await self._resolve_credentials(uow, integration)
        conn = PrometheusConnector(
            self._build_context(integration),
            creds,
            self._settings,
            transport=self._transport,
        )
        try:
            samples = await conn.query_range(
                metric_name=metric_name,
                service=service,
                start=start,
                end=end,
                step_seconds=step_seconds,
            )
        except ConnectorError as exc:
            return TelemetryQueryResponse(
                availability=(
                    DataAvailability.PERMISSION_FAILURE
                    if exc.code == "permission_failure"
                    else DataAvailability.PROVIDER_UNAVAILABLE
                ),
                provider="prometheus",
                service=service,
                window_start=start,
                window_end=end,
                message=exc.message,
            )
        finally:
            await conn.aclose()

        items = [
            NormalizedObservation(
                observation_type="metric",
                source_provider="prometheus",
                integration_id=integration.id,
                workspace_id=integration.workspace_id,
                project_id=integration.project_id,
                service=service,
                observed_at=s.timestamp,
                source_ref=s.provenance_ref,
                metric_name=s.metric_name,
                metric_value=s.value,
                metadata={"labels": s.labels},
            )
            for s in samples
        ]
        return TelemetryQueryResponse(
            availability=DataAvailability.AVAILABLE if items else DataAvailability.EMPTY,
            provider="prometheus",
            service=service,
            window_start=start,
            window_end=end,
            items=items,
        )

    async def query_logs(
        self,
        uow: UnitOfWork,
        *,
        integration: Integration,
        service: str,
        start: datetime,
        end: datetime,
        limit: int = 200,
    ) -> TelemetryQueryResponse:
        """Query scoped, redacted logs via LokiConnector."""
        _validate_window(start, end)
        if integration.provider_type != "loki":
            return TelemetryQueryResponse(
                availability=DataAvailability.UNSUPPORTED_CAPABILITY,
                provider=integration.provider_type,
                service=service,
                window_start=start,
                window_end=end,
                message="Selected integration does not support log queries.",
            )
        check_read_permission(integration.permissions_scope, ReadPermission.LOGS_READ)
        validate_service_in_scope(integration.scoped_resources, service)
        creds = await self._resolve_credentials(uow, integration)
        conn = LokiConnector(
            self._build_context(integration),
            creds,
            self._settings,
            transport=self._transport,
        )
        try:
            logs = await conn.query_logs(service=service, start=start, end=end, limit=limit)
        except ConnectorError as exc:
            return TelemetryQueryResponse(
                availability=DataAvailability.PROVIDER_UNAVAILABLE,
                provider="loki",
                service=service,
                window_start=start,
                window_end=end,
                message=exc.message,
            )
        finally:
            await conn.aclose()

        items = [
            NormalizedObservation(
                observation_type="log",
                source_provider="loki",
                integration_id=integration.id,
                workspace_id=integration.workspace_id,
                project_id=integration.project_id,
                service=service,
                observed_at=entry.timestamp,
                source_ref=entry.provenance_ref,
                log_level=entry.level,
                message=entry.message,
                metadata={"labels": entry.labels},
            )
            for entry in logs
        ]
        return TelemetryQueryResponse(
            availability=DataAvailability.AVAILABLE if items else DataAvailability.EMPTY,
            provider="loki",
            service=service,
            window_start=start,
            window_end=end,
            items=items,
        )

    async def get_alerts(
        self,
        *,
        integration_id: UUID,
        service: str,
        start: datetime,
        end: datetime,
    ) -> TelemetryQueryResponse:
        """Report honest alert-retrieval availability (no fake alert responses)."""
        _validate_window(start, end)
        return TelemetryQueryResponse(
            availability=DataAvailability.UNSUPPORTED_CAPABILITY,
            provider="alerts",
            service=service,
            window_start=start,
            window_end=end,
            message=(
                f"Live Alertmanager/Prometheus /api/v1/alerts polling is not implemented "
                f"for integration {integration_id} in Phase 6; use POST /api/v1/telemetry/events."
            ),
        )

    async def get_service_health(self, *, service_id: str) -> ServiceHealthResponse:
        """Return honest unknown availability when no live probe is configured."""
        return ServiceHealthResponse(
            service_id=service_id,
            availability=DataAvailability.EMPTY,
            status="unknown",
            checked_at=datetime.now(tz=UTC),
            message="No recent verified health observation recorded for this service.",
        )
