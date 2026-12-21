"""Watch Manager REST endpoints (``/api/v1/watches``)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.auth.schemas import PaginatedResponse
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.integrations import WatchSession
from ev_masre_core.persistence.repositories.base import MAX_PAGE_LIMIT, PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError
from ev_masre_core.watches.schemas import (
    WatchCreateRequest,
    WatchEventResponse,
    WatchResponse,
    WatchStatusResponse,
    WatchUpdateRequest,
)
from ev_masre_core.watches.service import WatchManager

router = APIRouter(prefix="/watches", tags=["Watches"])
_manager = WatchManager()


async def _auth_ws(uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")


async def _load_watch(
    uow: UnitOfWork, *, watch_id: UUID, user: User, permission: str
) -> WatchSession:
    watch = await uow.watches.get_by_id_unchecked(watch_id)
    if watch is None:
        raise NotFoundError("Watch not found.", details={"entity": "watch_session"})
    found = await uow.workspace_members.get_active_membership(
        workspace_id=watch.workspace_id, user_id=user.id
    )
    if found is None:
        raise NotFoundError("Watch not found.", details={"entity": "watch_session"})
    if not has_permission(found[1].name, permission):
        raise ForbiddenError("Insufficient permissions.", code="permission_denied")
    return watch


@router.post("", response_model=WatchResponse, status_code=status.HTTP_201_CREATED)
async def create_watch(
    body: WatchCreateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WatchResponse:
    """Create a paused monitoring watch configuration."""
    uow = UnitOfWork(session)
    await _auth_ws(
        uow, workspace_id=body.workspace_id, user=current_user, permission="incident:create"
    )
    watch = await _manager.create_watch(
        uow,
        actor=current_user,
        workspace_id=body.workspace_id,
        project_id=body.project_id,
        integration_id=body.integration_id,
        service_name=body.service_name,
        poll_interval_sec=body.poll_interval_sec,
        query_config=body.query_config,
    )
    return WatchResponse.model_validate(watch)


@router.get("", response_model=PaginatedResponse[WatchResponse])
async def list_watches(
    workspace_id: UUID = Query(...),  # noqa: B008
    project_id: UUID | None = Query(default=None),  # noqa: B008
    watch_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[WatchResponse]:
    """List watches scoped to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _auth_ws(uow, workspace_id=workspace_id, user=current_user, permission="telemetry:read")
    page = await uow.watches.list_by_workspace(
        workspace_id=workspace_id,
        project_id=project_id,
        status=watch_status,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[WatchResponse.model_validate(w) for w in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.get("/{watch_id}", response_model=WatchResponse)
async def get_watch(
    watch_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WatchResponse:
    """Retrieve a single authorized watch."""
    watch = await _load_watch(
        UnitOfWork(session), watch_id=watch_id, user=current_user, permission="telemetry:read"
    )
    return WatchResponse.model_validate(watch)


@router.patch("/{watch_id}", response_model=WatchResponse)
async def update_watch(
    watch_id: UUID,
    body: WatchUpdateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WatchResponse:
    """Update watch interval or query configuration."""
    uow = UnitOfWork(session)
    watch = await _load_watch(
        uow, watch_id=watch_id, user=current_user, permission="incident:update"
    )
    updated = await _manager.update_watch(
        uow,
        actor=current_user,
        watch=watch,
        poll_interval_sec=body.poll_interval_sec,
        query_config=body.query_config,
    )
    return WatchResponse.model_validate(updated)


@router.post("/{watch_id}/start", response_model=WatchResponse)
async def start_watch(
    watch_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WatchResponse:
    """Idempotently record start intent (workers start in Phase 7)."""
    uow = UnitOfWork(session)
    watch = await _load_watch(
        uow, watch_id=watch_id, user=current_user, permission="incident:update"
    )
    return WatchResponse.model_validate(
        await _manager.request_start(uow, actor=current_user, watch=watch)
    )


@router.post("/{watch_id}/stop", response_model=WatchResponse)
async def stop_watch(
    watch_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WatchResponse:
    """Idempotently record stop intent."""
    uow = UnitOfWork(session)
    watch = await _load_watch(
        uow, watch_id=watch_id, user=current_user, permission="incident:update"
    )
    return WatchResponse.model_validate(
        await _manager.request_stop(uow, actor=current_user, watch=watch)
    )


@router.get("/{watch_id}/status", response_model=WatchStatusResponse)
async def get_watch_status(
    watch_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WatchStatusResponse:
    """Return requested state alongside honest worker execution state."""
    uow = UnitOfWork(session)
    watch = await _load_watch(
        uow, watch_id=watch_id, user=current_user, permission="telemetry:read"
    )
    cp = await uow.watches.get_checkpoint(
        workspace_id=watch.workspace_id, watch_session_id=watch.id
    )
    return WatchStatusResponse(
        watch_id=watch.id,
        status=watch.status,
        requested_state=watch.status,
        worker_execution_state="not_started_phase6",
        last_seen_at=cp.last_seen_at if cp else None,
        last_success_at=cp.last_success_at if cp else None,
        cursor_value=cp.cursor_value if cp else None,
        consecutive_failures=cp.consecutive_failures if cp else 0,
    )


@router.get("/{watch_id}/events", response_model=PaginatedResponse[WatchEventResponse])
async def get_watch_events(
    watch_id: UUID,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[WatchEventResponse]:
    """List immutable watch events with pagination."""
    uow = UnitOfWork(session)
    watch = await _load_watch(
        uow, watch_id=watch_id, user=current_user, permission="telemetry:read"
    )
    page = await uow.watches.list_events(
        workspace_id=watch.workspace_id,
        watch_session_id=watch.id,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[WatchEventResponse.model_validate(e) for e in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )
