"""Workspace- and project-scoped repository for watches, checkpoints, and events."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.models.integrations import (
    WatchCheckpoint,
    WatchEvent,
    WatchSession,
)
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class WatchRepository:
    """Strictly scoped persistence for watch sessions, checkpoints, and events."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, watch: WatchSession) -> WatchSession:
        """Persist a new watch session within the caller's transaction."""
        self._session.add(watch)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="watch_session") from exc
        return watch

    async def get_by_id_unchecked(self, watch_id: UUID) -> WatchSession | None:
        """Fetch watch by ID solely so auth guards verify workspace membership."""
        result = await self._session.execute(
            select(WatchSession).where(WatchSession.id == watch_id)
        )
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID | None = None,
        status: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[WatchSession]:
        """List watches scoped strictly to ``workspace_id``."""
        page = pagination or PaginationParams()
        stmt = select(WatchSession).where(WatchSession.workspace_id == workspace_id)
        if project_id is not None:
            stmt = stmt.where(WatchSession.project_id == project_id)
        if status is not None:
            stmt = stmt.where(WatchSession.status == status)
        stmt = (
            stmt.order_by(WatchSession.created_at.desc(), WatchSession.id.desc())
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

    async def get_checkpoint(
        self, *, workspace_id: UUID, watch_session_id: UUID
    ) -> WatchCheckpoint | None:
        """Fetch latest checkpoint for a scoped watch."""
        stmt = select(WatchCheckpoint).where(
            WatchCheckpoint.workspace_id == workspace_id,
            WatchCheckpoint.watch_session_id == watch_session_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def add_checkpoint(self, checkpoint: WatchCheckpoint) -> WatchCheckpoint:
        """Persist a new watch checkpoint."""
        self._session.add(checkpoint)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="watch_checkpoint") from exc
        return checkpoint

    async def append_event(self, event: WatchEvent) -> WatchEvent:
        """Append an immutable watch event."""
        self._session.add(event)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="watch_event") from exc
        return event

    async def list_events(
        self,
        *,
        workspace_id: UUID,
        watch_session_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[WatchEvent]:
        """List immutable events for a scoped watch."""
        page = pagination or PaginationParams()
        stmt = (
            select(WatchEvent)
            .where(
                WatchEvent.workspace_id == workspace_id,
                WatchEvent.watch_session_id == watch_session_id,
            )
            .order_by(WatchEvent.occurred_at.desc(), WatchEvent.id.desc())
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
