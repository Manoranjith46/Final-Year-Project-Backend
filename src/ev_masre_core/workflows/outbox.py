"""Transactional PostgreSQL-to-Redis Streams outbox dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ev_masre_core.persistence.enums import JobStatus, OutboxStatus
from ev_masre_core.persistence.models.workflow import JobRecord, OutboxEvent
from ev_masre_core.persistence.repositories.workflow import JobRepository, OutboxRepository
from ev_masre_core.workflows.contracts import (
    CURRENT_MESSAGE_SCHEMA_VERSION,
    FailureCategory,
    JobMessageEnvelope,
    compute_retry_delay_seconds,
)
from ev_masre_core.workflows.streams import RedisStreamsTransport, stream_name_for_env


@dataclass(frozen=True, slots=True)
class DispatchBatchResult:
    """Summary of one bounded outbox dispatch iteration."""

    claimed: int
    published: int
    failed: int
    abandoned_requeued: int = 0


def _build_envelope_from_outbox(event: OutboxEvent, *, job_id: UUID) -> JobMessageEnvelope:
    """Build a credential-free versioned envelope referencing PostgreSQL IDs only."""
    payload = event.payload or {}
    project_raw = payload.get("project_id")
    project_id = UUID(str(project_raw)) if project_raw else None
    workflow_raw = payload.get("workflow_id")
    workflow_id = UUID(str(workflow_raw)) if workflow_raw else None
    return JobMessageEnvelope(
        schema_version=event.schema_version or CURRENT_MESSAGE_SCHEMA_VERSION,
        message_id=str(event.id),
        job_id=job_id,
        workflow_id=workflow_id,
        job_type=event.event_type,
        workspace_id=event.workspace_id,
        project_id=project_id,
        aggregate_id=event.aggregate_id,
        correlation_id=event.correlation_id,
        attempt=event.attempts,
        dispatch_generation=max(1, event.attempts),
    )


class OutboxDispatcher:
    """Publishes pending ``outbox_events`` rows to Redis Streams safely.

    Follows strict transaction boundaries:
    1. Short DB transaction claims eligible rows (``FOR UPDATE SKIP LOCKED``),
       increments ``attempts``, pushes ``available_at`` forward as a claim lease,
       and commits.
    2. Redis ``XADD`` runs **outside** any DB transaction.
    3. Short DB transaction marks rows ``published`` or reschedules with
       bounded exponential backoff on failure.

    Because PostgreSQL and Redis do not share a 2PC transaction, crashes after
    ``XADD`` but before DB confirmation may emit duplicates. Downstream workers
    handle duplicates safely using stable ``message_id`` and durable ``job_id``.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        transport: RedisStreamsTransport,
        environment: str,
        batch_size: int = 20,
        claim_lease_seconds: int = 60,
        max_attempts: int = 5,
    ) -> None:
        """Initialize dispatcher with session factory and Redis Streams transport."""
        self._session_factory = session_factory
        self._transport = transport
        self._environment = environment
        self._batch_size = max(1, min(batch_size, 200))
        self._claim_lease_seconds = max(10, claim_lease_seconds)
        self._max_attempts = max(1, max_attempts)

    async def dispatch_once(self, *, now: datetime | None = None) -> DispatchBatchResult:
        """Run one bounded dispatch iteration."""
        current = now or datetime.now(tz=UTC)
        claimed_items: list[tuple[UUID, str, JobMessageEnvelope]] = []

        async with self._session_factory() as session:
            outbox_repo = OutboxRepository(session)
            job_repo = JobRepository(session)
            rows = await outbox_repo.claim_pending_batch(now=current, limit=self._batch_size)
            for row in rows:
                row.attempts += 1
                row.available_at = current + timedelta(seconds=self._claim_lease_seconds)
                job_id = await self._ensure_job_record(row=row, job_repo=job_repo)
                target_stream = row.stream_name or stream_name_for_env(
                    environment=self._environment, base_name="jobs"
                )
                envelope = _build_envelope_from_outbox(row, job_id=job_id)
                claimed_items.append((row.id, target_stream, envelope))
            await session.commit()

        published = 0
        failed = 0
        for outbox_id, target_stream, envelope in claimed_items:
            try:
                stream_msg_id = await self._transport.publish(
                    stream_name=target_stream, envelope=envelope
                )
            except Exception as exc:
                failed += 1
                await self._record_failure(
                    outbox_id=outbox_id,
                    attempt=envelope.attempt,
                    error_category=FailureCategory.TRANSIENT_REDIS.value,
                    error_summary=type(exc).__name__,
                    now=current,
                )
            else:
                published += 1
                await self._record_published(
                    outbox_id=outbox_id,
                    job_id=envelope.job_id,
                    stream_message_id=stream_msg_id,
                    now=current,
                )

        return DispatchBatchResult(
            claimed=len(claimed_items),
            published=published,
            failed=failed,
        )

    async def _ensure_job_record(self, *, row: OutboxEvent, job_repo: JobRepository) -> UUID:
        payload = row.payload or {}
        existing_job_id = payload.get("job_id")
        if existing_job_id:
            parsed = UUID(str(existing_job_id))
            found = await job_repo.get_by_id(parsed)
            if found is not None:
                return found.id
        job = JobRecord(
            workspace_id=row.workspace_id,
            job_type=row.event_type,
            correlation_id=row.correlation_id,
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=3,
        )
        await job_repo.add(job)
        payload["job_id"] = str(job.id)
        row.payload = dict(payload)
        return job.id

    async def _record_published(
        self,
        *,
        outbox_id: UUID,
        job_id: UUID,
        stream_message_id: str,
        now: datetime,
    ) -> None:
        async with self._session_factory() as session:
            row = await session.get(OutboxEvent, outbox_id)
            if row is not None and row.status == OutboxStatus.PENDING.value:
                row.status = OutboxStatus.PUBLISHED.value
                row.published_at = now
                row.error_category = None
                row.last_error = None
            job = await session.get(JobRecord, job_id)
            if job is not None and job.stream_message_id is None:
                job.stream_message_id = stream_message_id
            await session.commit()

    async def _record_failure(
        self,
        *,
        outbox_id: UUID,
        attempt: int,
        error_category: str,
        error_summary: str,
        now: datetime,
    ) -> None:
        async with self._session_factory() as session:
            row = await session.get(OutboxEvent, outbox_id)
            if row is None or row.status != OutboxStatus.PENDING.value:
                return
            row.error_category = error_category
            row.last_error = error_summary[:500]
            if attempt >= self._max_attempts:
                row.status = OutboxStatus.FAILED.value
            else:
                delay = compute_retry_delay_seconds(attempt)
                row.available_at = now + timedelta(seconds=delay)
            await session.commit()

    async def reconcile_stranded_jobs(
        self,
        *,
        now: datetime | None = None,
        stale_after_seconds: int = 300,
        limit: int = 20,
    ) -> int:
        """Re-publish durable ``queued`` jobs whose transport message appears stranded."""
        current = now or datetime.now(tz=UTC)
        cutoff = current - timedelta(seconds=max(30, stale_after_seconds))
        republished = 0
        to_publish: list[tuple[UUID, str, JobMessageEnvelope]] = []

        async with self._session_factory() as session:
            stmt = (
                select(JobRecord)
                .where(
                    JobRecord.status == JobStatus.QUEUED.value,
                    JobRecord.updated_at <= cutoff,
                )
                .order_by(JobRecord.updated_at.asc())
                .limit(max(1, min(limit, 100)))
            )
            jobs = list((await session.execute(stmt)).scalars().all())
            for job in jobs:
                stream_name = stream_name_for_env(environment=self._environment, base_name="jobs")
                envelope = JobMessageEnvelope(
                    schema_version=CURRENT_MESSAGE_SCHEMA_VERSION,
                    job_id=job.id,
                    job_type=job.job_type,
                    workspace_id=job.workspace_id,
                    correlation_id=job.correlation_id,
                    attempt=job.attempts,
                    dispatch_generation=max(1, job.attempts + 1),
                )
                to_publish.append((job.id, stream_name, envelope))

        for job_id, stream_name, envelope in to_publish:
            stream_msg_id = await self._transport.publish(
                stream_name=stream_name, envelope=envelope
            )
            async with self._session_factory() as session:
                db_job = await session.get(JobRecord, job_id)
                if db_job is not None and db_job.status == JobStatus.QUEUED.value:
                    db_job.stream_message_id = stream_msg_id
                    db_job.updated_at = current
                await session.commit()
            republished += 1
        return republished


__all__: list[Any] = ["DispatchBatchResult", "OutboxDispatcher"]
