"""Real database-backed workspace dashboard summary endpoint (``/api/v1/dashboard``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.enums import ApprovalStatus, IncidentStatus, WatchStatus
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.persistence.models.integrations import Integration, WatchSession
from ev_masre_core.persistence.models.investigations import Investigation
from ev_masre_core.persistence.models.safety import ApprovalRequest
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


@router.get("/summary")
async def get_dashboard_summary(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Return actual PostgreSQL counts scoped to ``workspace_id`` (zero fabricated metrics)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")

    total_incidents = int(
        (
            await session.execute(
                select(func.count(Incident.id)).where(Incident.workspace_id == workspace_id)
            )
        ).scalar_one()
    )
    open_incidents = int(
        (
            await session.execute(
                select(func.count(Incident.id)).where(
                    Incident.workspace_id == workspace_id,
                    Incident.status != IncidentStatus.RESOLVED.value,
                )
            )
        ).scalar_one()
    )
    total_investigations = int(
        (
            await session.execute(
                select(func.count(Investigation.id)).where(
                    Investigation.workspace_id == workspace_id
                )
            )
        ).scalar_one()
    )
    pending_approvals = int(
        (
            await session.execute(
                select(func.count(ApprovalRequest.id)).where(
                    ApprovalRequest.workspace_id == workspace_id,
                    ApprovalRequest.status == ApprovalStatus.PENDING.value,
                )
            )
        ).scalar_one()
    )
    total_integrations = int(
        (
            await session.execute(
                select(func.count(Integration.id)).where(Integration.workspace_id == workspace_id)
            )
        ).scalar_one()
    )
    active_watches = int(
        (
            await session.execute(
                select(func.count(WatchSession.id)).where(
                    WatchSession.workspace_id == workspace_id,
                    WatchSession.status == WatchStatus.ACTIVE.value,
                )
            )
        ).scalar_one()
    )

    return {
        "workspace_id": str(workspace_id),
        "total_incidents": total_incidents,
        "open_incidents": open_incidents,
        "total_investigations": total_investigations,
        "pending_approvals": pending_approvals,
        "total_integrations": total_integrations,
        "active_watches": active_watches,
    }
