"""Workspace- and project-scoped repositories for incidents and evidence."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.models.incidents import (
    EvidenceBundle,
    EvidenceBundleItem,
    EvidenceRecord,
    Incident,
    IncidentEvent,
)
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class IncidentRepository:
    """Strictly scoped persistence for incidents and append-only incident events."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, incident: Incident) -> Incident:
        """Insert a new incident within the caller's transaction."""
        self._session.add(incident)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="incident") from exc
        return incident

    async def get_by_id_unchecked(self, incident_id: UUID) -> Incident | None:
        """Fetch incident by ID solely so auth guards verify workspace membership."""
        result = await self._session.execute(select(Incident).where(Incident.id == incident_id))
        return result.scalar_one_or_none()

    async def get_active_by_dedup_key(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID,
        dedup_key: str,
    ) -> Incident | None:
        """Return an active (non-resolved) incident matching ``dedup_key``."""
        stmt = select(Incident).where(
            Incident.workspace_id == workspace_id,
            Incident.project_id == project_id,
            Incident.dedup_key == dedup_key,
            Incident.status != "resolved",
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID,
        incident_id: UUID,
    ) -> Incident | None:
        """Fetch an incident strictly scoped by workspace and project."""
        stmt = select(Incident).where(
            Incident.workspace_id == workspace_id,
            Incident.project_id == project_id,
            Incident.id == incident_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID | None = None,
        status: str | None = None,
        severity: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[Incident]:
        """List incidents scoped to workspace with optional project/status/severity filters."""
        page = pagination or PaginationParams()
        stmt = select(Incident).where(Incident.workspace_id == workspace_id)
        if project_id is not None:
            stmt = stmt.where(Incident.project_id == project_id)
        if status is not None:
            stmt = stmt.where(Incident.status == status)
        if severity is not None:
            stmt = stmt.where(Incident.severity == severity)
        stmt = (
            stmt.order_by(Incident.created_at.desc(), Incident.id.desc())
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

    async def list_by_project(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID,
        status: str | None = None,
        severity: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[Incident]:
        """List incidents scoped to workspace & project with bounded pagination."""
        page = pagination or PaginationParams()
        stmt = select(Incident).where(
            Incident.workspace_id == workspace_id,
            Incident.project_id == project_id,
        )
        if status is not None:
            stmt = stmt.where(Incident.status == status)
        if severity is not None:
            stmt = stmt.where(Incident.severity == severity)
        stmt = (
            stmt.order_by(Incident.created_at.desc(), Incident.id.desc())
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

    async def append_event(self, event: IncidentEvent) -> IncidentEvent:
        """Append an immutable timeline event (no update/delete exposed)."""
        self._session.add(event)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="incident_event") from exc
        return event

    async def list_events(
        self,
        *,
        workspace_id: UUID,
        incident_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[IncidentEvent]:
        """List immutable timeline events for a scoped incident."""
        page = pagination or PaginationParams()
        stmt = (
            select(IncidentEvent)
            .where(
                IncidentEvent.workspace_id == workspace_id,
                IncidentEvent.incident_id == incident_id,
            )
            .order_by(IncidentEvent.occurred_at.asc(), IncidentEvent.id.asc())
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


class EvidenceRepository:
    """Strictly workspace-scoped persistence for evidence records and bundles."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add_record(self, record: EvidenceRecord) -> EvidenceRecord:
        """Persist a provenance-backed evidence record."""
        self._session.add(record)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="evidence_record") from exc
        return record

    async def add_bundle(self, bundle: EvidenceBundle) -> EvidenceBundle:
        """Persist an evidence bundle."""
        self._session.add(bundle)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="evidence_bundle") from exc
        return bundle

    async def add_bundle_item(self, item: EvidenceBundleItem) -> EvidenceBundleItem:
        """Associate an evidence record with an evidence bundle."""
        self._session.add(item)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="evidence_bundle_item") from exc
        return item

    async def list_by_incident(
        self,
        *,
        workspace_id: UUID,
        incident_id: UUID,
        source_agent: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[EvidenceRecord]:
        """List evidence records scoped to ``workspace_id`` and ``incident_id``."""
        page = pagination or PaginationParams()
        stmt = select(EvidenceRecord).where(
            EvidenceRecord.workspace_id == workspace_id,
            EvidenceRecord.incident_id == incident_id,
        )
        if source_agent is not None:
            stmt = stmt.where(EvidenceRecord.source_agent == source_agent)
        stmt = (
            stmt.order_by(EvidenceRecord.created_at.asc(), EvidenceRecord.id.asc())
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
