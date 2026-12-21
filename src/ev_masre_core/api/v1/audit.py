"""Read-only append-only audit query endpoints (``/api/v1/audit``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.repositories.base import PaginationParams
from ev_masre_core.persistence.repositories.workflow import AuditRepository
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/audit", tags=["Audit"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, "audit:read"):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


def _serialize_event(ev: AuditEvent) -> dict[str, Any]:
    return {
        "id": str(ev.id),
        "workspace_id": str(ev.workspace_id) if ev.workspace_id else None,
        "actor_type": ev.actor_type,
        "actor_id": str(ev.actor_id) if ev.actor_id else None,
        "action": ev.action,
        "resource_type": ev.resource_type,
        "resource_id": str(ev.resource_id) if ev.resource_id else None,
        "request_id": ev.request_id,
        "correlation_id": ev.correlation_id,
        "outcome": ev.outcome,
        "metadata": ev.event_metadata,
        "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None,
    }


@router.get("/events")
async def list_audit_events(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    actor_id: Annotated[UUID | None, Query()] = None,
    action: Annotated[str | None, Query()] = None,
    outcome: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """List immutable audit events with filters and pagination."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user)
    pagination = PaginationParams(limit=limit, offset=(page - 1) * limit)
    result = await AuditRepository(session).list_filtered(
        workspace_id=workspace_id,
        actor_id=actor_id,
        action=action,
        outcome=outcome,
        resource_type=resource_type,
        since=since,
        until=until,
        pagination=pagination,
    )
    return {
        "items": [_serialize_event(ev) for ev in result.items],
        "page": page,
        "limit": limit,
        "has_more": result.has_more,
    }


@router.get("/events/{event_id}")
async def get_audit_event_detail(
    event_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve one immutable audit event strictly scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user)
    ev = await AuditRepository(session).get_by_id(workspace_id=workspace_id, event_id=event_id)
    if ev is None:
        raise NotFoundError("Audit event not found.", code="audit_event_not_found")
    return _serialize_event(ev)


@router.get("/incidents/{incident_id}")
async def list_incident_audit_events(
    incident_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """Retrieve append-only audit trail tied to a specific incident."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user)
    pagination = PaginationParams(limit=limit, offset=(page - 1) * limit)
    result = await AuditRepository(session).list_filtered(
        workspace_id=workspace_id,
        resource_id=incident_id,
        pagination=pagination,
    )
    return {
        "incident_id": str(incident_id),
        "items": [_serialize_event(ev) for ev in result.items],
        "page": page,
        "limit": limit,
        "has_more": result.has_more,
    }


__all__ = ["router"]
