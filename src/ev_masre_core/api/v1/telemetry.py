"""Telemetry read & signed operational event ingestion endpoints (``/api/v1/telemetry``)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session, get_settings
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.config.settings import Settings
from ev_masre_core.incidents.service import IncidentService
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.integrations import Integration
from ev_masre_core.persistence.models.workflow import IdempotencyKey
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    ValidationAppError,
)
from ev_masre_core.telemetry.schemas import (
    EventAcceptedResponse,
    OperationalEventRequest,
    ServiceHealthResponse,
    TelemetryQueryResponse,
)
from ev_masre_core.telemetry.service import TelemetryService
from ev_masre_core.telemetry.webhooks import verify_webhook_signature

router = APIRouter(prefix="/telemetry", tags=["Telemetry"])
_incident_service = IncidentService()


def _get_telemetry_service(request: Request) -> TelemetryService:
    return cast(TelemetryService, request.app.state.telemetry_service)


def _get_cipher(request: Request) -> CredentialCipher:
    return cast(CredentialCipher, request.app.state.credential_cipher)


async def _load_integration(uow: UnitOfWork, *, integration_id: UUID, user: User) -> Integration:
    integ = await uow.integrations.get_by_id_unchecked(integration_id)
    if integ is None:
        raise NotFoundError("Integration not found.", details={"entity": "integration"})
    found = await uow.workspace_members.get_active_membership(
        workspace_id=integ.workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Integration not found.", details={"entity": "integration"})
    if not has_permission(found[1].name, "telemetry:read"):
        raise ForbiddenError("Insufficient telemetry permissions.", code="permission_denied")
    return integ


@router.get("/metrics", response_model=TelemetryQueryResponse)
async def get_metrics(
    integration_id: UUID = Query(...),  # noqa: B008
    metric_name: str = Query(..., min_length=1),
    service: str = Query(..., min_length=1),
    start: datetime = Query(...),  # noqa: B008
    end: datetime = Query(...),  # noqa: B008
    step_seconds: int = Query(default=60, ge=1, le=3600),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    svc: TelemetryService = Depends(_get_telemetry_service),  # noqa: B008
) -> TelemetryQueryResponse:
    """Query scoped read-only metrics via the configured Prometheus connector."""
    uow = UnitOfWork(session)
    integ = await _load_integration(uow, integration_id=integration_id, user=current_user)
    return await svc.query_metrics(
        uow,
        integration=integ,
        metric_name=metric_name,
        service=service,
        start=start,
        end=end,
        step_seconds=step_seconds,
    )


@router.get("/logs", response_model=TelemetryQueryResponse)
async def get_logs(
    integration_id: UUID = Query(...),  # noqa: B008
    service: str = Query(..., min_length=1),
    start: datetime = Query(...),  # noqa: B008
    end: datetime = Query(...),  # noqa: B008
    limit: int = Query(default=200, ge=1, le=1000),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    svc: TelemetryService = Depends(_get_telemetry_service),  # noqa: B008
) -> TelemetryQueryResponse:
    """Query scoped, redacted logs via the configured Loki connector."""
    uow = UnitOfWork(session)
    integ = await _load_integration(uow, integration_id=integration_id, user=current_user)
    return await svc.query_logs(
        uow, integration=integ, service=service, start=start, end=end, limit=limit
    )


@router.get("/alerts", response_model=TelemetryQueryResponse)
async def get_alerts(
    integration_id: UUID = Query(...),  # noqa: B008
    service: str = Query(..., min_length=1),
    start: datetime = Query(...),  # noqa: B008
    end: datetime = Query(...),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    svc: TelemetryService = Depends(_get_telemetry_service),  # noqa: B008
) -> TelemetryQueryResponse:
    """Return honest alert-retrieval capability status (no fake alert responses)."""
    await _load_integration(UnitOfWork(session), integration_id=integration_id, user=current_user)
    return await svc.get_alerts(
        integration_id=integration_id, service=service, start=start, end=end
    )


@router.get("/services/{service_id}/health", response_model=ServiceHealthResponse)
async def get_service_health(
    service_id: str,
    _user: User = Depends(get_current_user),  # noqa: B008
    svc: TelemetryService = Depends(_get_telemetry_service),  # noqa: B008
) -> ServiceHealthResponse:
    """Return honest service health availability without fabricating healthy status."""
    return await svc.get_service_health(service_id=service_id)


@router.post("/events", response_model=EventAcceptedResponse, status_code=status.HTTP_202_ACCEPTED)
async def ingest_operational_event(
    body: OperationalEventRequest,
    request: Request,
    _settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    cipher: CredentialCipher = Depends(_get_cipher),  # noqa: B008
) -> EventAcceptedResponse:
    """Ingest HMAC-SHA256 signed operational event with replay & duplicate protection."""
    uow = UnitOfWork(session)
    integ = await uow.integrations.get_by_id_unchecked(body.integration_id)
    if integ is None or not integ.is_enabled or integ.project_id is None:
        raise UnauthorizedError("Unauthorized webhook integration.", code="invalid_integration")

    cred = await uow.integration_credentials.get_latest(
        workspace_id=integ.workspace_id, integration_id=integ.id
    )
    if cred is None:
        raise UnauthorizedError("Integration webhook secret not configured.", code="missing_secret")
    secret_map = cipher.decrypt(
        workspace_id=integ.workspace_id,
        integration_id=integ.id,
        key_version=cred.key_version,
        ciphertext=cred.ciphertext,
        nonce=cred.nonce,
        aad_hash=cred.aad_hash,
    )
    webhook_secret = secret_map.get("webhook_secret")
    if not isinstance(webhook_secret, str) or not webhook_secret:
        raise UnauthorizedError("Integration webhook secret missing.", code="missing_secret")

    raw_body = await request.body()
    verify_webhook_signature(
        secret=webhook_secret,
        signature_header=request.headers.get("x-ev-signature"),
        timestamp_header=request.headers.get("x-ev-timestamp"),
        raw_body=raw_body,
    )

    if body.observed_at.tzinfo is None:
        raise ValidationAppError("observed_at must be timezone-aware.")

    scope_key = f"webhook:{integ.id}:{body.delivery_id}"
    req_hash = hashlib.sha256(raw_body).hexdigest()
    existing_delivery = await uow.idempotency.get_by_scope_key(scope_key)
    if existing_delivery is not None:
        return EventAcceptedResponse(
            accepted=True,
            duplicate=True,
            delivery_id=body.delivery_id,
            correlation_id=scope_key,
        )

    try:
        await uow.idempotency.add(
            IdempotencyKey(
                workspace_id=integ.workspace_id,
                scope_key=scope_key,
                request_hash=req_hash,
                response_status=202,
                expires_at=datetime.now(tz=UTC) + timedelta(hours=24),
            )
        )
    except ConflictError:
        return EventAcceptedResponse(
            accepted=True,
            duplicate=True,
            delivery_id=body.delivery_id,
            correlation_id=scope_key,
        )

    incident, is_dup = await _incident_service.create_or_correlate(
        uow,
        workspace_id=integ.workspace_id,
        project_id=integ.project_id,
        actor_id=None,
        title=f"[{body.event_type}] {body.service_name}",
        symptom_summary=body.summary,
        severity=body.severity,
        service_names=[body.service_name],
        source="webhook",
        source_integration_id=integ.id,
        fingerprint=body.fingerprint,
        detected_at=body.observed_at.astimezone(UTC),
    )
    return EventAcceptedResponse(
        accepted=True,
        duplicate=is_dup,
        delivery_id=body.delivery_id,
        incident_id=incident.id,
        correlation_id=incident.correlation_id,
    )
