"""Public incident report endpoints (``/api/v1/reports``)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.persistence.enums import ReportFormat
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.repositories.base import PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.reports.service import ReportService, serialize_report
from ev_masre_core.reports.storage import sanitize_download_filename
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/reports", tags=["Reports"])
_service = ReportService()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
WorkspaceIdQuery = Annotated[UUID, Query(...)]
RequestIdHeader = Annotated[str | None, Header()]


class CreateReportRequest(BaseModel):
    """Documented request schema for queueing an incident report."""

    incident_id: UUID
    format: ReportFormat = ReportFormat.PDF
    include_evidence: bool = True
    include_audit: bool = True


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_report(
    body: CreateReportRequest,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> dict[str, Any]:
    """Queue asynchronous incident report generation (returns ``202 Accepted``)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="report:create")
    report, job = await _service.request_report(
        session,
        workspace_id=workspace_id,
        incident_id=body.incident_id,
        fmt=body.format,
        include_evidence=body.include_evidence,
        include_audit=body.include_audit,
        actor_id=user.id,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return {
        "report_id": str(report.id),
        "job_id": str(job.id),
        "status": report.status,
        "format": report.format,
    }


@router.get("")
async def list_reports(
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    incident_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    format_filter: Annotated[str | None, Query(alias="format")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """List authorized reports with pagination (``page=1``, ``limit=20``, max ``100``)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="report:read")
    pagination = PaginationParams(limit=limit, offset=(page - 1) * limit)
    result = await _service.list_reports(
        session,
        workspace_id=workspace_id,
        incident_id=incident_id,
        status_filter=status_filter,
        format_filter=format_filter,
        pagination=pagination,
    )
    return {
        "items": [serialize_report(r) for r in result.items],
        "page": page,
        "limit": limit,
        "has_more": result.has_more,
    }


@router.get("/{report_id}")
async def get_report_detail(
    report_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
) -> dict[str, Any]:
    """Return report metadata and generation status (no internal paths)."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="report:read")
    report = await _service.get_report(session, workspace_id=workspace_id, report_id=report_id)
    return serialize_report(report)


@router.get("/{report_id}/download")
async def download_report(
    report_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> Response:
    """Download a completed, integrity-verified report artifact."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="report:read")
    data, media_type, ext = await _service.download_report(
        session,
        workspace_id=workspace_id,
        report_id=report_id,
        actor_id=user.id,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    filename = sanitize_download_filename(f"incident-report-{report_id}", extension=ext)
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_report(
    report_id: UUID,
    workspace_id: WorkspaceIdQuery,
    user: CurrentUser,
    session: DbSession,
    x_request_id: RequestIdHeader = None,
) -> Response:
    """Apply retention removal without deleting source incident or audit history."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=user, permission="report:create")
    await _service.delete_report(
        session,
        workspace_id=workspace_id,
        report_id=report_id,
        actor_id=user.id,
        correlation_id=x_request_id or "",
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
