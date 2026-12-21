"""Workspace and membership REST endpoints (``/api/v1/workspaces``)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import (
    get_current_user,
    require_workspace_permission,
)
from ev_masre_core.auth.schemas import (
    PaginatedResponse,
    WorkspaceCreateRequest,
    WorkspaceMemberAddRequest,
    WorkspaceMemberResponse,
    WorkspaceMemberUpdateRequest,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)
from ev_masre_core.persistence.models.identity import User, WorkspaceMember
from ev_masre_core.persistence.repositories.base import MAX_PAGE_LIMIT, PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import NotFoundError
from ev_masre_core.workspaces.service import WorkspaceService

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])
_service = WorkspaceService()


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    body: WorkspaceCreateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceResponse:
    """Create a workspace; authenticated creator becomes ``admin``."""
    ws = await _service.create_workspace(
        UnitOfWork(session),
        creator=current_user,
        slug=body.slug,
        name=body.name,
    )
    return WorkspaceResponse.model_validate(ws)


@router.get("", response_model=PaginatedResponse[WorkspaceResponse])
async def list_workspaces(
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[WorkspaceResponse]:
    """List non-archived workspaces where the caller is an active member."""
    page = await UnitOfWork(session).workspaces.list_for_user(
        user_id=current_user.id,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[WorkspaceResponse.model_validate(w) for w in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(
    workspace_id: UUID,
    _ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:read")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceResponse:
    """Retrieve a workspace accessible to the caller."""
    ws = await UnitOfWork(session).workspaces.get_by_id(workspace_id)
    if ws is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    return WorkspaceResponse.model_validate(ws)


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
async def update_workspace(
    workspace_id: UUID,
    body: WorkspaceUpdateRequest,
    ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:update")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceResponse:
    """Update workspace metadata."""
    actor, _, _ = ctx
    ws = await _service.update_workspace(
        UnitOfWork(session),
        workspace_id=workspace_id,
        actor=actor,
        name=body.name,
    )
    return WorkspaceResponse.model_validate(ws)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: UUID,
    ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:delete")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> None:
    """Archive a workspace (preserves operational and audit history)."""
    actor, _, _ = ctx
    await _service.archive_workspace(
        UnitOfWork(session),
        workspace_id=workspace_id,
        actor=actor,
    )


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_workspace_member(
    workspace_id: UUID,
    body: WorkspaceMemberAddRequest,
    ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:manage_members")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceMemberResponse:
    """Add an existing user to a workspace within caller's delegated role authority."""
    actor, _, actor_role = ctx
    member, user, role = await _service.add_member(
        UnitOfWork(session),
        workspace_id=workspace_id,
        actor=actor,
        actor_role=actor_role,
        target_email=body.email,
        target_role_name=body.role_name,
    )
    return WorkspaceMemberResponse(
        id=member.id,
        workspace_id=member.workspace_id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role_name=role.name,
        status=member.status,
        joined_at=member.joined_at,
    )


@router.get(
    "/{workspace_id}/members",
    response_model=PaginatedResponse[WorkspaceMemberResponse],
)
async def list_workspace_members(
    workspace_id: UUID,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    _ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:read")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[WorkspaceMemberResponse]:
    """List workspace members with pagination."""
    page = await _service.list_members(
        UnitOfWork(session),
        workspace_id=workspace_id,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[
            WorkspaceMemberResponse(
                id=member.id,
                workspace_id=member.workspace_id,
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role_name=role.name,
                status=member.status,
                joined_at=member.joined_at,
            )
            for member, user, role in page.items
        ],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.patch(
    "/{workspace_id}/members/{member_id}",
    response_model=WorkspaceMemberResponse,
)
async def update_workspace_member(
    workspace_id: UUID,
    member_id: UUID,
    body: WorkspaceMemberUpdateRequest,
    ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:manage_members")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceMemberResponse:
    """Update a workspace member's role."""
    actor, _, actor_role = ctx
    member, user, role = await _service.update_member_role(
        UnitOfWork(session),
        workspace_id=workspace_id,
        member_id=member_id,
        actor=actor,
        actor_role=actor_role,
        new_role_name=body.role_name,
    )
    return WorkspaceMemberResponse(
        id=member.id,
        workspace_id=member.workspace_id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role_name=role.name,
        status=member.status,
        joined_at=member.joined_at,
    )


@router.delete(
    "/{workspace_id}/members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_workspace_member(
    workspace_id: UUID,
    member_id: UUID,
    ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("workspace:manage_members")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> None:
    """Remove a member from the workspace (final admin protected)."""
    actor, _, _ = ctx
    await _service.remove_member(
        UnitOfWork(session),
        workspace_id=workspace_id,
        member_id=member_id,
        actor=actor,
    )
