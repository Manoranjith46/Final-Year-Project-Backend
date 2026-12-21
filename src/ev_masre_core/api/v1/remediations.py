"""Public remediation and recovery status endpoints (``/api/v1/remediations``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.repositories.safety import RemediationRepository
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.remediation.service import RemediationService, serialize_remediation
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/remediations", tags=["Remediations"])
_service = RemediationService()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]
RequestIdHeader = Annotated[str | None, Header()]


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


@router.get("")
async def list_remediations(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    incident_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> dict[str, Any]:
    """List remediation actions strictly scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="remediation:read")
    rows = await _service.list_remediations(
        session,
        workspace_id=workspace_id,
        incident_id=incident_id,
        status_filter=status_filter,
    )
    return {"items": [serialize_remediation(r) for r in rows]}


@router.get("/{remediation_id}")
async def get_remediation_detail(
    remediation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve one remediation action record."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="remediation:read")
    action = await _service.get_remediation(
        session, workspace_id=workspace_id, remediation_id=remediation_id
    )
    return serialize_remediation(action)


@router.get("/{remediation_id}/status")
async def get_remediation_status(
    remediation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve concise execution status for polling."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="remediation:read")
    action = await _service.get_remediation(
        session, workspace_id=workspace_id, remediation_id=remediation_id
    )
    return {
        "id": str(action.id),
        "status": action.status,
        "executed_at": action.executed_at.isoformat() if action.executed_at else None,
        "result": action.result,
    }


@router.get("/{remediation_id}/recovery")
async def get_remediation_recovery(
    remediation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve independent post-remediation recovery verification checks."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="remediation:read")
    await _service.get_remediation(
        session, workspace_id=workspace_id, remediation_id=remediation_id
    )
    page = await RemediationRepository(session).list_recovery_checks(
        workspace_id=workspace_id, remediation_action_id=remediation_id
    )
    return {
        "remediation_id": str(remediation_id),
        "items": [
            {
                "id": str(c.id),
                "check_type": c.check_type,
                "status": c.status,
                "criteria": c.criteria,
                "observed_metrics": c.observed_metrics,
                "checked_at": c.checked_at.isoformat(),
            }
            for c in page.items
        ],
    }


@router.post("/{remediation_id}/execute", status_code=status.HTTP_202_ACCEPTED)
async def execute_remediation(
    remediation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Enqueue an approved remediation job (returns ``202``, never runs inline)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="remediation:authorize")
    job = await _service.request_execution(
        session,
        workspace_id=workspace_id,
        remediation_id=remediation_id,
        actor_id=user.id,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return {
        "remediation_id": str(remediation_id),
        "job_id": str(job.id),
        "status": "queued",
    }


@router.post("/{remediation_id}/cancel")
async def cancel_remediation(
    remediation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Cancel locally if not executing; report honestly if already dispatched."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="remediation:authorize")
    action, cancelled = await _service.cancel_remediation(
        session,
        workspace_id=workspace_id,
        remediation_id=remediation_id,
        actor_id=user.id,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return {
        "remediation_id": str(action.id),
        "cancelled_locally": cancelled,
        "status": action.status,
        "external_reversal_claimed": False,
    }


__all__ = ["router"]
