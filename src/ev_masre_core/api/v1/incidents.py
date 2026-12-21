"""Incident Manager REST endpoints (``/api/v1/incidents``)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.auth.schemas import PaginatedResponse
from ev_masre_core.incidents.schemas import (
    EvidenceRecordResponse,
    IncidentActionReasonRequest,
    IncidentCreateRequest,
    IncidentEventResponse,
    IncidentResponse,
    IncidentUpdateRequest,
)
from ev_masre_core.incidents.service import IncidentService
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.persistence.repositories.base import MAX_PAGE_LIMIT, PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/incidents", tags=["Incidents"])
_service = IncidentService()


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


async def _load_incident(
    uow: UnitOfWork, *, incident_id: UUID, user: User, permission: str
) -> Incident:
    incident = await uow.incidents.get_by_id_unchecked(incident_id)
    if incident is None:
        raise NotFoundError("Incident not found.", details={"entity": "incident"})
    found = await uow.workspace_members.get_active_membership(
        workspace_id=incident.workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Incident not found.", details={"entity": "incident"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")
    return incident


@router.get("", response_model=PaginatedResponse[IncidentResponse])
async def list_incidents(
    workspace_id: UUID = Query(...),  # noqa: B008
    project_id: UUID | None = Query(default=None),  # noqa: B008
    incident_status: str | None = Query(default=None, alias="status"),
    severity: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[IncidentResponse]:
    """List incidents strictly scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=current_user, permission="incident:read")
    page = await uow.incidents.list_by_workspace(
        workspace_id=workspace_id,
        project_id=project_id,
        status=incident_status,
        severity=severity,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[IncidentResponse.model_validate(i) for i in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.post("", response_model=IncidentResponse, status_code=status.HTTP_201_CREATED)
async def create_incident(
    body: IncidentCreateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IncidentResponse:
    """Create or correlate an incident atomically with timeline & pending outbox."""
    uow = UnitOfWork(session)
    await _auth_ws(
        uow, workspace_id=body.workspace_id, user=current_user, permission="incident:create"
    )
    incident, _ = await _service.create_or_correlate(
        uow,
        workspace_id=body.workspace_id,
        project_id=body.project_id,
        actor_id=current_user.id,
        title=body.title,
        symptom_summary=body.symptom_summary,
        severity=body.severity,
        service_names=body.service_names,
        source="manual",
        source_integration_id=body.source_integration_id,
        fingerprint=body.fingerprint,
        detected_at=body.detected_at,
    )
    return IncidentResponse.model_validate(incident)


@router.get("/{incident_id}", response_model=IncidentResponse)
async def get_incident(
    incident_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IncidentResponse:
    """Retrieve a single authorized incident."""
    incident = await _load_incident(
        UnitOfWork(session), incident_id=incident_id, user=current_user, permission="incident:read"
    )
    return IncidentResponse.model_validate(incident)


@router.patch("/{incident_id}", response_model=IncidentResponse)
async def update_incident(
    incident_id: UUID,
    body: IncidentUpdateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IncidentResponse:
    """Update non-lifecycle incident metadata (cannot bypass state machine)."""
    uow = UnitOfWork(session)
    incident = await _load_incident(
        uow, incident_id=incident_id, user=current_user, permission="incident:update"
    )
    updated = await _service.update_metadata(
        uow,
        incident=incident,
        actor=current_user,
        title=body.title,
        symptom_summary=body.symptom_summary,
        severity=body.severity,
    )
    return IncidentResponse.model_validate(updated)


@router.post("/{incident_id}/acknowledge", response_model=IncidentResponse)
async def acknowledge_incident(
    incident_id: UUID,
    body: IncidentActionReasonRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IncidentResponse:
    """Acknowledge an open incident."""
    uow = UnitOfWork(session)
    incident = await _load_incident(
        uow, incident_id=incident_id, user=current_user, permission="incident:update"
    )
    updated = await _service.acknowledge(
        uow, incident=incident, actor=current_user, reason=body.reason
    )
    return IncidentResponse.model_validate(updated)


@router.post("/{incident_id}/close", response_model=IncidentResponse)
async def close_incident(
    incident_id: UUID,
    body: IncidentActionReasonRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IncidentResponse:
    """Manually close an incident (distinct from verified Phase 10 recovery)."""
    uow = UnitOfWork(session)
    incident = await _load_incident(
        uow, incident_id=incident_id, user=current_user, permission="incident:update"
    )
    updated = await _service.close_manually(
        uow, incident=incident, actor=current_user, reason=body.reason
    )
    return IncidentResponse.model_validate(updated)


@router.post("/{incident_id}/reopen", response_model=IncidentResponse)
async def reopen_incident(
    incident_id: UUID,
    body: IncidentActionReasonRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IncidentResponse:
    """Reopen a previously resolved incident."""
    uow = UnitOfWork(session)
    incident = await _load_incident(
        uow, incident_id=incident_id, user=current_user, permission="incident:update"
    )
    updated = await _service.reopen(uow, incident=incident, actor=current_user, reason=body.reason)
    return IncidentResponse.model_validate(updated)


@router.get("/{incident_id}/timeline", response_model=PaginatedResponse[IncidentEventResponse])
async def get_incident_timeline(
    incident_id: UUID,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[IncidentEventResponse]:
    """Return immutable chronological timeline events for an incident."""
    uow = UnitOfWork(session)
    incident = await _load_incident(
        uow, incident_id=incident_id, user=current_user, permission="incident:read"
    )
    page = await uow.incidents.list_events(
        workspace_id=incident.workspace_id,
        incident_id=incident.id,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[IncidentEventResponse.model_validate(e) for e in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.get("/{incident_id}/evidence", response_model=PaginatedResponse[EvidenceRecordResponse])
async def get_incident_evidence(
    incident_id: UUID,
    source_agent: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[EvidenceRecordResponse]:
    """Return provenance-backed evidence records for an authorized incident."""
    uow = UnitOfWork(session)
    incident = await _load_incident(
        uow, incident_id=incident_id, user=current_user, permission="incident:read"
    )
    page = await uow.evidence.list_by_incident(
        workspace_id=incident.workspace_id,
        incident_id=incident.id,
        source_agent=source_agent,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[EvidenceRecordResponse.model_validate(r) for r in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )
