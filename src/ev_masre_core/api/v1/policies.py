"""Public policy management and deterministic evaluation APIs (``/api/v1/policies``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.safety.policy_engine import PolicyEvaluationInput, PolicyRules
from ev_masre_core.safety.service import PolicyService, serialize_policy
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/policies", tags=["Policies"])
_service = PolicyService()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]
RequestIdHeader = Annotated[str | None, Header()]


class CreatePolicyRequest(BaseModel):
    """Typed request payload for creating a versioned safety policy."""

    name: str = Field(..., min_length=1, max_length=160)
    allowed_action_types: list[str] = Field(default_factory=list)
    rules: PolicyRules = Field(default_factory=PolicyRules)
    required_approvals: int = Field(default=1, ge=1, le=10)
    approval_ttl_sec: int = Field(default=900, ge=60, le=86400)


class UpdatePolicyRequest(BaseModel):
    """Creates a new active policy version while preserving the prior version."""

    allowed_action_types: list[str] | None = None
    rules: PolicyRules | None = None
    required_approvals: int | None = Field(default=None, ge=1, le=10)
    approval_ttl_sec: int | None = Field(default=None, ge=60, le=86400)


class EvaluatePolicyRequest(BaseModel):
    """Inputs for deterministic policy evaluation (no LLM dependency)."""

    action_type: str = Field(..., min_length=1, max_length=128)
    target_service: str = Field(..., min_length=1, max_length=200)
    parameters: dict[str, Any] = Field(default_factory=dict)
    environment: str = Field(default="production", max_length=64)
    integration_active: bool = True
    has_action_permission: bool = True
    target_in_scope: bool = True
    has_valid_evidence: bool = True
    verification_verdict: str | None = "verified"
    investigation_status: str = "completed"


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_policy(
    body: CreatePolicyRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Create a versioned safety policy (requires ``policy:manage``)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="policy:manage")
    pol = await _service.create_policy(
        session,
        workspace_id=workspace_id,
        actor_id=user.id,
        name=body.name,
        allowed_action_types=body.allowed_action_types,
        rules=body.rules,
        required_approvals=body.required_approvals,
        approval_ttl_sec=body.approval_ttl_sec,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return serialize_policy(pol)


@router.get("")
async def list_policies(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """List workspace policies (requires ``policy:read``)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="policy:read")
    rows = await _service.list_policies(session, workspace_id=workspace_id, active_only=active_only)
    return {"items": [serialize_policy(r) for r in rows]}


# Static `/evaluate` MUST be registered before parameterized `/{policy_id}`.
@router.post("/evaluate")
async def evaluate_policy_endpoint(
    body: EvaluatePolicyRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Deterministically evaluate action eligibility against active policies."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="policy:read")
    res = await _service.evaluate_for_workspace(
        session,
        inp=PolicyEvaluationInput(
            workspace_id=workspace_id,
            action_type=body.action_type,
            target_service=body.target_service,
            parameters=body.parameters,
            environment=body.environment,
            integration_active=body.integration_active,
            has_action_permission=body.has_action_permission,
            target_in_scope=body.target_in_scope,
            has_valid_evidence=body.has_valid_evidence,
            verification_verdict=body.verification_verdict,
            investigation_status=body.investigation_status,
        ),
    )
    return {
        "decision": res.outcome.value,
        "risk_level": res.risk_level,
        "requires_human_approval": res.requires_human_approval,
        "matched_policy_id": str(res.matched_policy_id) if res.matched_policy_id else None,
        "matched_policy_version": res.matched_policy_version,
        "required_approvals": res.required_approvals,
        "approval_ttl_sec": res.approval_ttl_sec,
        "reasons": res.reasons,
    }


@router.get("/{policy_id}")
async def get_policy_detail(
    policy_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve one workspace-scoped policy."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="policy:read")
    pol = await _service.get_policy(session, workspace_id=workspace_id, policy_id=policy_id)
    return serialize_policy(pol)


@router.patch("/{policy_id}")
async def update_policy(
    policy_id: UUID,
    body: UpdatePolicyRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Create a new active policy version preserving historical rows."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="policy:manage")
    pol = await _service.create_new_version(
        session,
        workspace_id=workspace_id,
        policy_id=policy_id,
        actor_id=user.id,
        allowed_action_types=body.allowed_action_types,
        rules=body.rules,
        required_approvals=body.required_approvals,
        approval_ttl_sec=body.approval_ttl_sec,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return serialize_policy(pol)


@router.delete("/{policy_id}")
async def delete_policy(
    policy_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Archive/deactivate a policy (never hard-deletes audit history)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="policy:manage")
    pol = await _service.archive_policy(
        session,
        workspace_id=workspace_id,
        policy_id=policy_id,
        actor_id=user.id,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return serialize_policy(pol)


__all__ = ["router"]
