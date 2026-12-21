"""Repositories for append-only audit events, reports, outbox, jobs, and idempotency."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.enums import JobStatus, OutboxStatus
from ev_masre_core.persistence.models.workflow import (
    AuditEvent,
    IdempotencyKey,
    JobRecord,
    OutboxEvent,
    Report,
)
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class AuditRepository:
    """Strictly append-only repository for immutable :class:`AuditEvent` rows."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def append(self, event: AuditEvent) -> AuditEvent:
        """Append a new immutable audit event within the caller's transaction."""
        self._session.add(event)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="audit_event") from exc
        return event

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[AuditEvent]:
        """List immutable audit events scoped to ``workspace_id``."""
        page = pagination or PaginationParams()
        stmt = (
            select(AuditEvent)
            .where(AuditEvent.workspace_id == workspace_id)
            .order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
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

    async def get_by_id(self, *, workspace_id: UUID, event_id: UUID) -> AuditEvent | None:
        """Fetch one immutable audit event strictly scoped to ``workspace_id``."""
        stmt = select(AuditEvent).where(
            AuditEvent.workspace_id == workspace_id,
            AuditEvent.id == event_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_filtered(
        self,
        *,
        workspace_id: UUID,
        actor_id: UUID | None = None,
        action: str | None = None,
        outcome: str | None = None,
        resource_type: str | None = None,
        resource_id: UUID | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[AuditEvent]:
        """List immutable audit events with approved filters and stable ordering."""
        page = pagination or PaginationParams()
        stmt = select(AuditEvent).where(AuditEvent.workspace_id == workspace_id)
        if actor_id is not None:
            stmt = stmt.where(AuditEvent.actor_id == actor_id)
        if action is not None:
            stmt = stmt.where(AuditEvent.action == action)
        if outcome is not None:
            stmt = stmt.where(AuditEvent.outcome == outcome)
        if resource_type is not None:
            stmt = stmt.where(AuditEvent.resource_type == resource_type)
        if resource_id is not None:
            stmt = stmt.where(AuditEvent.resource_id == resource_id)
        if since is not None:
            stmt = stmt.where(AuditEvent.occurred_at >= since)
        if until is not None:
            stmt = stmt.where(AuditEvent.occurred_at <= until)
        stmt = (
            stmt.order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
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


class OutboxRepository:
    """Persistence for transactional outbox events with ``FOR UPDATE SKIP LOCKED`` claim."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, event: OutboxEvent) -> OutboxEvent:
        """Insert an outbox event into the active domain transaction."""
        self._session.add(event)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="outbox_event") from exc
        return event

    async def list_pending(self, *, limit: int = 50) -> list[OutboxEvent]:
        """Return bounded pending outbox events ordered by availability."""
        bounded = max(1, min(limit, 200))
        stmt = (
            select(OutboxEvent)
            .where(OutboxEvent.status == OutboxStatus.PENDING.value)
            .order_by(OutboxEvent.available_at.asc(), OutboxEvent.id.asc())
            .limit(bounded)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def claim_pending_batch(self, *, now: datetime, limit: int = 20) -> list[OutboxEvent]:
        """Claim eligible pending outbox rows via ``FOR UPDATE SKIP LOCKED``."""
        bounded = max(1, min(limit, 200))
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.status == OutboxStatus.PENDING.value,
                OutboxEvent.available_at <= now,
            )
            .order_by(OutboxEvent.available_at.asc(), OutboxEvent.id.asc())
            .limit(bounded)
            .with_for_update(skip_locked=True)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class JobRepository:
    """Persistence for durable job records with lease & fencing protection."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, job: JobRecord) -> JobRecord:
        """Persist a new durable job record."""
        self._session.add(job)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="job_record") from exc
        return job

    async def get_by_id(self, job_id: UUID) -> JobRecord | None:
        """Fetch a job record by primary key."""
        result = await self._session.execute(select(JobRecord).where(JobRecord.id == job_id))
        return result.scalar_one_or_none()

    async def claim_job_lease(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        now: datetime,
        locked_until: datetime,
    ) -> bool:
        """Atomically acquire lease if queued/retrying or previously expired."""
        stmt = (
            update(JobRecord)
            .where(
                JobRecord.id == job_id,
                (
                    JobRecord.status.in_([JobStatus.QUEUED.value, JobStatus.RETRYING.value])
                    | (
                        (JobRecord.status == JobStatus.RUNNING.value)
                        & (JobRecord.locked_until <= now)
                    )
                ),
            )
            .values(
                status=JobStatus.RUNNING.value,
                locked_by=worker_id,
                locked_until=locked_until,
                attempts=JobRecord.attempts + 1,
            )
        )
        result = await self._session.execute(stmt)
        return bool(getattr(result, "rowcount", 0))

    async def list_dlq(self, *, limit: int = 50) -> list[JobRecord]:
        """Return bounded dead-letter job records for operator inspection."""
        bounded = max(1, min(limit, 200))
        stmt = (
            select(JobRecord)
            .where(JobRecord.status == JobStatus.DLQ.value)
            .order_by(JobRecord.updated_at.desc())
            .limit(bounded)
        )
        return list((await self._session.execute(stmt)).scalars().all())


class IdempotencyRepository:
    """Persistence for scoped HTTP/workflow idempotency keys."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, record: IdempotencyKey) -> IdempotencyKey:
        """Persist a new idempotency key (raises ConflictError on duplicate)."""
        self._session.add(record)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="idempotency_key") from exc
        return record

    async def get_by_scope_key(self, scope_key: str) -> IdempotencyKey | None:
        """Fetch an idempotency record by its unique scope key."""
        stmt = select(IdempotencyKey).where(IdempotencyKey.scope_key == scope_key)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()


class ReportRepository:
    """Workspace-scoped persistence for incident report metadata."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, report: Report) -> Report:
        """Persist a new incident report record."""
        self._session.add(report)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="report") from exc
        return report

    async def get_by_id(self, *, workspace_id: UUID, report_id: UUID) -> Report | None:
        """Fetch a report strictly scoped to ``workspace_id``."""
        stmt = select(Report).where(Report.workspace_id == workspace_id, Report.id == report_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        *,
        workspace_id: UUID,
        incident_id: UUID | None = None,
        status_filter: str | None = None,
        format_filter: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[Report]:
        """List workspace reports with optional filters and pagination."""
        page = pagination or PaginationParams()
        stmt = select(Report).where(Report.workspace_id == workspace_id)
        if incident_id is not None:
            stmt = stmt.where(Report.incident_id == incident_id)
        if status_filter is not None:
            stmt = stmt.where(Report.status == status_filter)
        if format_filter is not None:
            stmt = stmt.where(Report.format == format_filter)
        stmt = (
            stmt.order_by(Report.created_at.desc(), Report.id.desc())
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
