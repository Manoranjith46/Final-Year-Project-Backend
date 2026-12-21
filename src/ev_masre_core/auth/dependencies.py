"""Reusable FastAPI authentication, workspace, and project authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session, get_settings
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.auth.tokens import verify_access_token
from ev_masre_core.config.settings import Settings
from ev_masre_core.persistence.models.identity import Project, User, WorkspaceMember
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError, UnauthorizedError


def _extract_bearer_token(request: Request) -> str:
    header = request.headers.get("authorization")
    if not header:
        raise UnauthorizedError(
            "Authentication required.",
            code="missing_authorization",
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise UnauthorizedError(
            "Invalid authorization header format.",
            code="invalid_authorization",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return parts[1].strip()


async def get_current_user(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> User:
    """Validate Bearer JWT, verify active user & unrevoked session server-side."""
    token = _extract_bearer_token(request)
    claims = verify_access_token(settings, token)
    uow = UnitOfWork(session)

    session_row = await uow.sessions.get_by_id(claims.session_id)
    if (
        session_row is None
        or session_row.user_id != claims.user_id
        or session_row.revoked_at is not None
    ):
        raise UnauthorizedError(
            "Session is no longer valid.",
            code="session_revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await uow.users.get_by_id(claims.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError(
            "Account is inactive or unavailable.",
            code="account_disabled",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_workspace_member() -> Callable[..., Any]:
    """Verify the authenticated user holds active membership in ``workspace_id``."""

    async def _dependency(
        workspace_id: UUID,
        current_user: User = Depends(get_current_user),  # noqa: B008
        session: AsyncSession = Depends(get_db_session),  # noqa: B008
    ) -> tuple[User, WorkspaceMember, str]:
        uow = UnitOfWork(session)
        found = await uow.workspace_members.get_active_membership(
            workspace_id=workspace_id,
            user_id=current_user.id,
        )
        if found is None:
            raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
        member, role = found
        return current_user, member, role.name

    return _dependency


def require_workspace_permission(permission: str) -> Callable[..., Any]:
    """Verify active workspace membership AND required server-authoritative permission."""

    async def _dependency(
        workspace_id: UUID,
        current_user: User = Depends(get_current_user),  # noqa: B008
        session: AsyncSession = Depends(get_db_session),  # noqa: B008
    ) -> tuple[User, WorkspaceMember, str]:
        uow = UnitOfWork(session)
        found = await uow.workspace_members.get_active_membership(
            workspace_id=workspace_id,
            user_id=current_user.id,
        )
        if found is None:
            raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
        member, role = found
        if not has_permission(role.name, permission):
            raise ForbiddenError(
                "Insufficient workspace permissions.",
                code="permission_denied",
                details={"required_permission": permission},
            )
        return current_user, member, role.name

    return _dependency


def require_project_permission(permission: str) -> Callable[..., Any]:
    """Verify project exists, caller belongs to its workspace, and holds permission."""

    async def _dependency(
        project_id: UUID,
        current_user: User = Depends(get_current_user),  # noqa: B008
        session: AsyncSession = Depends(get_db_session),  # noqa: B008
    ) -> tuple[User, Project, str]:
        uow = UnitOfWork(session)
        project = await uow.projects.get_by_id_unchecked(project_id)
        if project is None:
            raise NotFoundError("Project not found.", details={"entity": "project"})

        found = await uow.workspace_members.get_active_membership(
            workspace_id=project.workspace_id,
            user_id=current_user.id,
        )
        if found is None:
            # Mask cross-workspace project existence with 404.
            raise NotFoundError("Project not found.", details={"entity": "project"})
        _, ws_role = found

        proj_role = await uow.projects.get_member_role(
            workspace_id=project.workspace_id,
            project_id=project.id,
            user_id=current_user.id,
        )
        effective_role = proj_role.name if proj_role is not None else ws_role.name
        if not has_permission(effective_role, permission):
            raise ForbiddenError(
                "Insufficient project permissions.",
                code="permission_denied",
                details={"required_permission": permission},
            )
        return current_user, project, effective_role

    return _dependency
