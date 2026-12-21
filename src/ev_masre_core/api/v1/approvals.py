"""Public human approval management endpoints (``/api/v1/approvals``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.enums import ApprovalDecisionValue
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.safety.service import ApprovalService, serialize_approval
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/approvals", tags=["Approvals"])
_service = ApprovalService()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]
RequestIdHeader = Annotated[str | None, Header()]


class ApprovalDecisionRequest(BaseModel):
    """Optional comment attached to an approval or rejection decision."""

    comment: str | None = Field(default=None, max_length=1000)


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


@router.get("")
async def list_approvals(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> dict[str, Any]:
    """List approval requests scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="approval:read")
    rows = await _service.list_requests(
        session, workspace_id=workspace_id, status_filter=status_filter
    )
    return {"items": [serialize_approval(r) for r in rows]}


@router.get("/{approval_id}")
async def get_approval_detail(
    approval_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve one approval request strictly scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="approval:read")
    req = await _service.get_request(session, workspace_id=workspace_id, approval_id=approval_id)
    return serialize_approval(req)


@router.get("/{approval_id}/status")
async def get_approval_status(
    approval_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve concise approval state for polling."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="approval:read")
    req = await _service.get_request(session, workspace_id=workspace_id, approval_id=approval_id)
    return {
        "id": str(req.id),
        "status": req.status,
        "action_params_hash": req.action_params_hash,
        "expires_at": req.expires_at.isoformat(),
        "remediation_executed": False,
    }


@router.post("/{approval_id}/approve")
async def approve_request(
    approval_id: UUID,
    body: ApprovalDecisionRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Record an authorized human approval (never executes remediation)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="approval:decide")
    req = await _service.decide(
        session,
        workspace_id=workspace_id,
        approval_id=approval_id,
        approver_id=user.id,
        approver_type="user",
        decision=ApprovalDecisionValue.APPROVE,
        comment=body.comment,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return serialize_approval(req)


@router.post("/{approval_id}/reject")
async def reject_request(
    approval_id: UUID,
    body: ApprovalDecisionRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Record an authorized human rejection."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="approval:decide")
    req = await _service.decide(
        session,
        workspace_id=workspace_id,
        approval_id=approval_id,
        approver_id=user.id,
        approver_type="user",
        decision=ApprovalDecisionValue.REJECT,
        comment=body.comment,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return serialize_approval(req)


__all__ = ["router"]
