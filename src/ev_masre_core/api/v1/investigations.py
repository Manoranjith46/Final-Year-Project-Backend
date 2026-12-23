"""Public investigation REST endpoints under ``/api/v1``."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.ai_integration.service import InvestigationService
from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.incidents import EvidenceRecord as CoreEvidenceRow
from ev_masre_core.persistence.models.investigations import Investigation
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(tags=["Investigations"])
_service = InvestigationService()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]
RequestIdHeader = Annotated[str | None, Header()]


class StartInvestigationRequest(BaseModel):
    """Bounded options accepted when requesting a new AI investigation."""

    enable_verification_llm: bool = True
    max_refinement_retries: int = Field(default=1, ge=0, le=1)


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


def _serialize_investigation(inv: Investigation) -> dict[str, Any]:
    return {
        "id": str(inv.id),
        "workspace_id": str(inv.workspace_id),
        "project_id": str(inv.project_id),
        "incident_id": str(inv.incident_id),
        "trace_id": inv.trace_id,
        "contract_version": inv.contract_version,
        "status": inv.status,
        "ai_status": inv.ai_status,
        "verification_verdict": inv.verification_verdict,
        "confidence_score": (
            float(inv.confidence_score) if inv.confidence_score is not None else None
        ),
        "confidence_level": inv.confidence_level,
        "summary": inv.summary,
        "model_provider": inv.model_provider,
        "model_name": inv.model_name,
        "refinement_attempts": inv.refinement_attempts,
        "approval_required": inv.approval_required,
        "remediation_executed": inv.remediation_executed,
        "total_duration_ms": inv.total_duration_ms,
        "token_usage": inv.token_usage,
        "failure_category": inv.failure_category,
        "warnings": inv.warnings,
        "errors": inv.errors,
        "started_at": inv.started_at.isoformat() if inv.started_at else None,
        "completed_at": inv.completed_at.isoformat() if inv.completed_at else None,
    }


@router.post(
    "/incidents/{incident_id}/investigations",
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_incident_investigation(
    incident_id: UUID,
    body: StartInvestigationRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Queue a durable multi-agent investigation (returns ``202 Accepted``)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="investigation:trigger")
    inv, job = await _service.start_investigation(
        session,
        workspace_id=workspace_id,
        incident_id=incident_id,
        actor_id=user.id,
        correlation_id=x_request_id or f"inv-req:{incident_id}",
        enable_verification_llm=body.enable_verification_llm,
        max_refinement_retries=body.max_refinement_retries,
    )
    await session.commit()
    return {
        "investigation_id": str(inv.id),
        "job_id": str(job.id),
        "trace_id": inv.trace_id,
        "status": inv.status,
        "approval_required": True,
        "remediation_executed": False,
    }


@router.get("/investigations")
async def list_investigations(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    incident_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """List persisted investigations scoped strictly to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    stmt = select(Investigation).where(Investigation.workspace_id == workspace_id)
    if incident_id is not None:
        stmt = stmt.where(Investigation.incident_id == incident_id)
    stmt = stmt.order_by(Investigation.created_at.desc()).offset(offset).limit(limit + 1)
    rows = list((await session.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    return {
        "items": [_serialize_investigation(inv) for inv in rows[:limit]],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
    }


@router.get("/investigations/{investigation_id}")
async def get_investigation_detail(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve full investigation metadata scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    inv = await _service.get_investigation(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    return _serialize_investigation(inv)


@router.get("/investigations/{investigation_id}/status")
async def get_investigation_status(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Retrieve concise asynchronous status for polling."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    inv = await _service.get_investigation(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    return {
        "investigation_id": str(inv.id),
        "status": inv.status,
        "verification_verdict": inv.verification_verdict,
        "approval_required": inv.approval_required,
        "remediation_executed": inv.remediation_executed,
    }


@router.post(
    "/investigations/{investigation_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_investigation_endpoint(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Retry a failed/partial/inconclusive/cancelled investigation preserving history."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="investigation:trigger")
    inv, job = await _service.retry_investigation(
        session,
        workspace_id=workspace_id,
        investigation_id=investigation_id,
        actor_id=user.id,
        correlation_id=x_request_id or f"inv-retry:{investigation_id}",
    )
    await session.commit()
    return {
        "investigation_id": str(inv.id),
        "job_id": str(job.id),
        "trace_id": inv.trace_id,
        "status": inv.status,
        "approval_required": True,
        "remediation_executed": False,
    }


@router.get("/investigations/{investigation_id}/evidence")
async def get_investigation_evidence(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Return authorized incident evidence associated with the investigation."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    inv = await _service.get_investigation(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    stmt = select(CoreEvidenceRow).where(
        CoreEvidenceRow.workspace_id == workspace_id,
        CoreEvidenceRow.incident_id == inv.incident_id,
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return {
        "investigation_id": str(inv.id),
        "items": [
            {
                "id": str(r.id),
                "external_evidence_id": r.external_evidence_id,
                "source_agent": r.source_agent,
                "summary": r.summary,
                "provenance": r.provenance,
            }
            for r in rows
        ],
    }


@router.get("/investigations/{investigation_id}/hypotheses")
async def get_investigation_hypotheses(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Return ranked root-cause hypotheses for the investigation."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    rows = await _service.get_hypotheses(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    return {
        "investigation_id": str(investigation_id),
        "items": [
            {
                "rank": d.rank,
                "title": d.title,
                "root_cause_summary": d.root_cause_summary,
                "confidence_score": float(d.confidence_score),
                "confidence_level": d.confidence_level,
                "distinction_notes": d.distinction_notes,
            }
            for d in rows
        ],
    }


@router.get("/investigations/{investigation_id}/diagnosis")
async def get_investigation_diagnosis(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Return primary diagnosis summary (rank 1 hypothesis) if available."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    inv = await _service.get_investigation(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    rows = await _service.get_hypotheses(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    primary = rows[0] if rows else None
    return {
        "investigation_id": str(inv.id),
        "status": inv.status,
        "summary": inv.summary,
        "primary_hypothesis": (
            {
                "rank": primary.rank,
                "title": primary.title,
                "root_cause_summary": primary.root_cause_summary,
                "confidence_score": float(primary.confidence_score),
                "confidence_level": primary.confidence_level,
            }
            if primary is not None
            else None
        ),
        "approval_required": inv.approval_required,
        "remediation_executed": inv.remediation_executed,
    }


@router.get("/investigations/{investigation_id}/verification")
async def get_investigation_verification(
    investigation_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Return independent verification verdict and findings for an investigation."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="incident:read")
    row = await _service.get_verification(
        session, workspace_id=workspace_id, investigation_id=investigation_id
    )
    if row is None:
        return {"investigation_id": str(investigation_id), "verification": None}
    return {
        "investigation_id": str(investigation_id),
        "verification": {
            "verdict": row.verdict,
            "safety_compliant": row.safety_compliant,
            "calibrated_confidence": float(row.calibrated_confidence),
            "checks_passed": row.checks_passed,
            "issues_found": row.issues_found,
        },
    }


__all__ = ["router"]
