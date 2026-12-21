"""Workspace-scoped repositories for integrations and encrypted credentials."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.models.integrations import Integration, IntegrationCredential
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class IntegrationRepository:
    """Strictly workspace-scoped persistence for :class:`Integration` metadata."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, integration: Integration) -> Integration:
        """Insert a new integration record within the caller's transaction."""
        self._session.add(integration)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="integration") from exc
        return integration

    async def get_by_id_unchecked(self, integration_id: UUID) -> Integration | None:
        """Fetch an integration by ID solely so auth guards verify workspace membership."""
        result = await self._session.execute(
            select(Integration).where(Integration.id == integration_id)
        )
        return result.scalar_one_or_none()

    async def get_by_id(
        self,
        *,
        workspace_id: UUID,
        integration_id: UUID,
    ) -> Integration | None:
        """Fetch an integration strictly scoped to ``workspace_id``."""
        stmt = select(Integration).where(
            Integration.workspace_id == workspace_id,
            Integration.id == integration_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID | None = None,
        provider_type: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[Integration]:
        """List integrations belonging to ``workspace_id`` with bounded pagination."""
        page = pagination or PaginationParams()
        stmt = select(Integration).where(Integration.workspace_id == workspace_id)
        if project_id is not None:
            stmt = stmt.where(Integration.project_id == project_id)
        if provider_type is not None:
            stmt = stmt.where(Integration.provider_type == provider_type)
        stmt = (
            stmt.order_by(Integration.created_at.desc(), Integration.id.desc())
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

    async def list_enabled_for_user(self, *, user_id: UUID) -> list[Integration]:
        """List integrations across active workspaces belonging to ``user_id``."""
        from ev_masre_core.persistence.enums import MembershipStatus
        from ev_masre_core.persistence.models.identity import WorkspaceMember

        stmt = (
            select(Integration)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Integration.workspace_id)
            .where(
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.status == MembershipStatus.ACTIVE.value,
            )
            .order_by(Integration.workspace_id.asc(), Integration.name.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())


class IntegrationCredentialRepository:
    """Strictly workspace-scoped persistence for encrypted credential blobs."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, cred: IntegrationCredential) -> IntegrationCredential:
        """Insert a new encrypted credential version."""
        self._session.add(cred)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="integration_credential") from exc
        return cred

    async def get_latest(
        self,
        *,
        workspace_id: UUID,
        integration_id: UUID,
    ) -> IntegrationCredential | None:
        """Fetch the most recently created encrypted credential for an integration."""
        stmt = (
            select(IntegrationCredential)
            .where(
                IntegrationCredential.workspace_id == workspace_id,
                IntegrationCredential.integration_id == integration_id,
            )
            .order_by(IntegrationCredential.created_at.desc(), IntegrationCredential.id.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()
