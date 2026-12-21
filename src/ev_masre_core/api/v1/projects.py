"""Project management REST endpoints with workspace & project scoping."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import (
    require_project_permission,
    require_workspace_permission,
)
from ev_masre_core.auth.schemas import (
    PaginatedResponse,
    ProjectCreateRequest,
    ProjectResponse,
    ProjectUpdateRequest,
)
from ev_masre_core.persistence.models.identity import Project, User, WorkspaceMember
from ev_masre_core.persistence.repositories.base import MAX_PAGE_LIMIT, PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.projects.service import ProjectService

router = APIRouter(tags=["Projects"])
_service = ProjectService()


@router.post(
    "/workspaces/{workspace_id}/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project(
    workspace_id: UUID,
    body: ProjectCreateRequest,
    ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("project:create")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ProjectResponse:
    """Create a project inside ``workspace_id``."""
    actor, _, _ = ctx
    project = await _service.create_project(
        UnitOfWork(session),
        workspace_id=workspace_id,
        actor=actor,
        slug=body.slug,
        name=body.name,
        environment=body.environment,
        default_config=body.default_config,
    )
    return ProjectResponse.model_validate(project)


@router.get(
    "/workspaces/{workspace_id}/projects",
    response_model=PaginatedResponse[ProjectResponse],
)
async def list_workspace_projects(
    workspace_id: UUID,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    _ctx: tuple[User, WorkspaceMember, str] = Depends(  # noqa: B008
        require_workspace_permission("project:read")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[ProjectResponse]:
    """List projects belonging to ``workspace_id``."""
    page = await UnitOfWork(session).projects.list_by_workspace(
        workspace_id=workspace_id,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[ProjectResponse.model_validate(p) for p in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.get("/projects/{project_id}", response_model=ProjectResponse)
async def get_project(
    ctx: tuple[User, Project, str] = Depends(  # noqa: B008
        require_project_permission("project:read")
    ),
) -> ProjectResponse:
    """Retrieve a project after verifying workspace & project authorization."""
    _, project, _ = ctx
    return ProjectResponse.model_validate(project)


@router.patch("/projects/{project_id}", response_model=ProjectResponse)
async def update_project(
    body: ProjectUpdateRequest,
    ctx: tuple[User, Project, str] = Depends(  # noqa: B008
        require_project_permission("project:update")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ProjectResponse:
    """Update project metadata (cannot transfer project across workspaces)."""
    actor, project, _ = ctx
    updated = await _service.update_project(
        UnitOfWork(session),
        project=project,
        actor=actor,
        name=body.name,
        environment=body.environment,
        default_config=body.default_config,
    )
    return ProjectResponse.model_validate(updated)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    ctx: tuple[User, Project, str] = Depends(  # noqa: B008
        require_project_permission("project:delete")
    ),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> None:
    """Archive project while preserving operational and audit history."""
    actor, project, _ = ctx
    await _service.archive_project(UnitOfWork(session), project=project, actor=actor)
