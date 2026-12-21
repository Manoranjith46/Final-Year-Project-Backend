"""Public AI agent catalog, status, and execution history endpoints (``/api/v1/agents``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.ai_integration.service import (
    InvestigationService,
    get_canonical_agent,
    list_canonical_agents,
)
from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.investigations import AgentExecutionRun
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/agents", tags=["Agents"])
_service = InvestigationService()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, "incident:read"):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


def _serialize_run(run: AgentExecutionRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "workspace_id": str(run.workspace_id),
        "investigation_id": str(run.investigation_id),
        "agent_name": run.agent_name,
        "status": run.status,
        "model_provider": run.model_provider,
        "model_name": run.model_name,
        "duration_ms": run.duration_ms,
        "warnings": run.warnings,
        "error_code": run.error_code,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
    }


@router.get("")
async def list_agents(_user: CurrentUser) -> dict[str, Any]:
    """List the 5 canonical EV-MASRE AI agents and their declared capabilities."""
    return {"items": list_canonical_agents()}


# Static `/executions` paths MUST be declared before parameterized `/{agent_id}` routes.
@router.get("/executions")
async def list_agent_executions(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    investigation_id: Annotated[UUID | None, Query()] = None,
    agent_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """List actual stored agent execution records scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user)
    rows = await _service.list_agent_executions(
        session,
        workspace_id=workspace_id,
        investigation_id=investigation_id,
        agent_id=agent_id,
        limit=limit,
    )
    return {"items": [_serialize_run(r) for r in rows]}


@router.get("/executions/{execution_id}")
async def get_agent_execution_detail(
    execution_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve one agent execution record strictly scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user)
    run = await _service.get_agent_execution(
        session, workspace_id=workspace_id, execution_id=execution_id
    )
    return _serialize_run(run)


@router.get("/{agent_id}")
async def get_agent_detail(agent_id: str, _user: CurrentUser) -> dict[str, Any]:
    """Return metadata for a canonical EV-MASRE agent."""
    info = get_canonical_agent(agent_id)
    if info is None:
        raise NotFoundError(f"Agent '{agent_id}' not found.", code="agent_not_found")
    return info


@router.get("/{agent_id}/status")
async def get_agent_status(
    agent_id: str,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Distinguish declared configuration from actual observed execution status."""
    info = get_canonical_agent(agent_id)
    if info is None:
        raise NotFoundError(f"Agent '{agent_id}' not found.", code="agent_not_found")
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user)
    recent = await _service.list_agent_executions(
        session, workspace_id=workspace_id, agent_id=agent_id, limit=1
    )
    latest = recent[0] if recent else None
    return {
        "agent_id": agent_id,
        "configured": True,
        "availability": "unknown_until_ai_service_connected" if latest is None else "observed",
        "latest_execution_status": latest.status if latest is not None else None,
        "latest_execution_at": (
            latest.ended_at.isoformat() if latest is not None and latest.ended_at else None
        ),
    }


__all__ = ["router"]
