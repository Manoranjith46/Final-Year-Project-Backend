"""Repositories for users, roles, sessions, password resets, workspaces, and projects."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.enums import MembershipStatus, WorkspaceStatus
from ev_masre_core.persistence.models.identity import (
    PasswordResetToken,
    Project,
    ProjectMember,
    Role,
    User,
    UserSession,
    Workspace,
    WorkspaceMember,
)
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class UserRepository:
    """Async persistence access for :class:`User` records (no hidden commits)."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, user: User) -> User:
        """Persist a new user within the caller's transaction."""
        self._session.add(user)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="user") from exc
        return user

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Fetch a user by primary key."""
        result = await self._session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Fetch a user by normalized email address."""
        result = await self._session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()


class RoleRepository:
    """Async lookup and seeding support for RBAC :class:`Role` records."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def get_by_id(self, role_id: UUID) -> Role | None:
        """Fetch a role by primary key."""
        result = await self._session.execute(select(Role).where(Role.id == role_id))
        return result.scalar_one_or_none()

    async def get_by_name(self, name: str) -> Role | None:
        """Fetch a role by unique name."""
        result = await self._session.execute(select(Role).where(Role.name == name))
        return result.scalar_one_or_none()

    async def add(self, role: Role) -> Role:
        """Persist a role record."""
        self._session.add(role)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="role") from exc
        return role


class SessionRepository:
    """Concurrency-safe persistence for refresh :class:`UserSession` records."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, user_session: UserSession) -> UserSession:
        """Persist a new refresh session."""
        self._session.add(user_session)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="user_session") from exc
        return user_session

    async def get_by_id(self, session_id: UUID) -> UserSession | None:
        """Fetch a session by primary key."""
        result = await self._session.execute(
            select(UserSession).where(UserSession.id == session_id)
        )
        return result.scalar_one_or_none()

    async def get_by_digest_for_update(self, digest: str) -> UserSession | None:
        """Fetch a session row locked ``FOR UPDATE`` for safe refresh rotation."""
        stmt = (
            select(UserSession).where(UserSession.refresh_token_digest == digest).with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_family(self, *, family_id: UUID, revoked_at: datetime) -> None:
        """Revoke every active session in a refresh-token family."""
        stmt = (
            update(UserSession)
            .where(UserSession.family_id == family_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )
        await self._session.execute(stmt)

    async def revoke_all_for_user(self, *, user_id: UUID, revoked_at: datetime) -> None:
        """Revoke every active session belonging to ``user_id``."""
        stmt = (
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )
        await self._session.execute(stmt)


class PasswordResetRepository:
    """Concurrency-safe persistence for single-use :class:`PasswordResetToken` rows."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, token_row: PasswordResetToken) -> PasswordResetToken:
        """Persist a new hashed reset token."""
        self._session.add(token_row)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="password_reset_token") from exc
        return token_row

    async def get_by_digest_for_update(self, digest: str) -> PasswordResetToken | None:
        """Lock and fetch a reset token by SHA-256 digest."""
        stmt = (
            select(PasswordResetToken)
            .where(PasswordResetToken.token_digest == digest)
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()


class WorkspaceRepository:
    """Async persistence access for :class:`Workspace` records."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, workspace: Workspace) -> Workspace:
        """Persist a new workspace within the caller's transaction."""
        self._session.add(workspace)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="workspace") from exc
        return workspace

    async def get_by_id(self, workspace_id: UUID) -> Workspace | None:
        """Fetch a workspace by ID."""
        result = await self._session.execute(select(Workspace).where(Workspace.id == workspace_id))
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Workspace | None:
        """Fetch a workspace by unique slug."""
        result = await self._session.execute(select(Workspace).where(Workspace.slug == slug))
        return result.scalar_one_or_none()

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[Workspace]:
        """List non-archived workspaces where ``user_id`` holds active membership."""
        page = pagination or PaginationParams()
        stmt = (
            select(Workspace)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.status == MembershipStatus.ACTIVE.value,
                Workspace.status != WorkspaceStatus.ARCHIVED.value,
            )
            .order_by(Workspace.created_at.desc(), Workspace.id.desc())
            .limit(page.limit + 1)
            .offset(page.offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return Page(
            items=rows[: page.limit],
            limit=page.limit,
            offset=page.offset,
            has_more=len(rows) > page.limit,
        )


class WorkspaceMemberRepository:
    """Workspace-scoped persistence for :class:`WorkspaceMember` records."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, member: WorkspaceMember) -> WorkspaceMember:
        """Persist a new workspace membership."""
        self._session.add(member)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="workspace_member") from exc
        return member

    async def get_active_membership(
        self,
        *,
        workspace_id: UUID,
        user_id: UUID,
    ) -> tuple[WorkspaceMember, Role] | None:
        """Return active membership and its authoritative role."""
        stmt = (
            select(WorkspaceMember, Role)
            .join(Role, Role.id == WorkspaceMember.role_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.status == MembershipStatus.ACTIVE.value,
            )
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            return None
        return (row[0], row[1])

    async def get_by_id(
        self,
        *,
        workspace_id: UUID,
        member_id: UUID,
    ) -> WorkspaceMember | None:
        """Fetch a membership strictly scoped to ``workspace_id``."""
        stmt = select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.id == member_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[tuple[WorkspaceMember, User, Role]]:
        """List workspace memberships joined with user and role metadata."""
        page = pagination or PaginationParams()
        stmt = (
            select(WorkspaceMember, User, Role)
            .join(User, User.id == WorkspaceMember.user_id)
            .join(Role, Role.id == WorkspaceMember.role_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.status != MembershipStatus.REMOVED.value,
            )
            .order_by(WorkspaceMember.created_at.asc(), WorkspaceMember.id.asc())
            .limit(page.limit + 1)
            .offset(page.offset)
        )
        rows = [(r[0], r[1], r[2]) for r in (await self._session.execute(stmt)).all()]
        return Page(
            items=rows[: page.limit],
            limit=page.limit,
            offset=page.offset,
            has_more=len(rows) > page.limit,
        )

    async def count_active_by_role(self, *, workspace_id: UUID, role_name: str) -> int:
        """Count active members holding ``role_name`` (protects final workspace admin)."""
        stmt = (
            select(WorkspaceMember.id)
            .join(Role, Role.id == WorkspaceMember.role_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.status == MembershipStatus.ACTIVE.value,
                Role.name == role_name,
            )
        )
        return len((await self._session.execute(stmt)).all())


class ProjectRepository:
    """Workspace-scoped async persistence access for :class:`Project` records."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, project: Project) -> Project:
        """Persist a new project within the caller's transaction."""
        self._session.add(project)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="project") from exc
        return project

    async def get_by_id(self, *, workspace_id: UUID, project_id: UUID) -> Project | None:
        """Fetch a project strictly scoped to ``workspace_id``."""
        stmt = select(Project).where(
            Project.workspace_id == workspace_id,
            Project.id == project_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_unchecked(self, project_id: UUID) -> Project | None:
        """Fetch a project by ID solely so auth guards can verify workspace membership."""
        result = await self._session.execute(select(Project).where(Project.id == project_id))
        return result.scalar_one_or_none()

    async def get_member_role(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID,
        user_id: UUID,
    ) -> Role | None:
        """Fetch optional project-level role override for ``user_id``."""
        stmt = (
            select(Role)
            .join(ProjectMember, ProjectMember.role_id == Role.id)
            .where(
                ProjectMember.workspace_id == workspace_id,
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[Project]:
        """List projects in ``workspace_id`` with deterministic ordering."""
        page = pagination or PaginationParams()
        stmt = (
            select(Project)
            .where(Project.workspace_id == workspace_id)
            .order_by(Project.created_at.desc(), Project.id.desc())
            .limit(page.limit + 1)
            .offset(page.offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return Page(
            items=rows[: page.limit],
            limit=page.limit,
            offset=page.offset,
            has_more=len(rows) > page.limit,
        )
