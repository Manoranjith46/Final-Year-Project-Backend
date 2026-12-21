"""Standalone asynchronous background worker runtime for Redis Streams jobs."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ev_masre_core.persistence.enums import JobStatus
from ev_masre_core.persistence.models.workflow import JobRecord
from ev_masre_core.persistence.repositories.workflow import JobRepository
from ev_masre_core.workflows.contracts import (
    FailureCategory,
    JobMessageEnvelope,
    compute_retry_delay_seconds,
    is_retryable,
)
from ev_masre_core.workflows.handlers import (
    JobContext,
    JobExecutionError,
    JobHandlerRegistry,
)
from ev_masre_core.workflows.observability import WorkerCounters
from ev_masre_core.workflows.state_machine import (
    TERMINAL_JOB_STATUSES,
    build_worker_consumer_id,
    compute_lease_expiry,
    is_lease_valid,
)
from ev_masre_core.workflows.streams import RedisStreamsTransport, StreamEntry

logger = logging.getLogger(__name__)


class AsyncWorker:
    """Independent Redis Streams worker enforcing DB-authoritative leases and ack ordering.

    A stream message is acknowledged (``XACK``) **only after** PostgreSQL has
    durably recorded one of:
    - ``succeeded`` (or deferred without losing durability),
    - a valid previously completed duplicate,
    - a scheduled ``retrying`` state, or
    - terminal ``dlq`` disposition.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        transport: RedisStreamsTransport,
        registry: JobHandlerRegistry,
        stream_name: str,
        group_name: str,
        consumer_id: str | None = None,
        concurrency: int = 4,
        lease_seconds: int = 120,
        job_timeout_seconds: float = 60.0,
        read_count: int = 10,
        block_ms: int = 1000,
    ) -> None:
        """Configure worker runtime."""
        self._session_factory = session_factory
        self._transport = transport
        self._registry = registry
        self._stream_name = stream_name
        self._group_name = group_name
        self.consumer_id = consumer_id or build_worker_consumer_id(
            hostname=socket.gethostname(),
            pid=os.getpid(),
            instance_id=uuid4(),
        )
        self._concurrency = max(1, min(concurrency, 64))
        self._lease_seconds = max(10, lease_seconds)
        self._job_timeout_seconds = max(1.0, job_timeout_seconds)
        self._read_count = max(1, min(read_count, 100))
        self._block_ms = max(100, block_ms)
        self._semaphore = asyncio.Semaphore(self._concurrency)
        self._stop_event = asyncio.Event()
        self.metrics = WorkerCounters()
        self.running = False

    def request_shutdown(self) -> None:
        """Signal the worker loop to drain in-flight tasks and exit gracefully."""
        self._stop_event.set()

    async def process_entry(self, entry: StreamEntry, *, now: datetime | None = None) -> bool:
        """Process one validated stream entry; return ``True`` iff acked safely."""
        current = now or datetime.now(tz=UTC)
        envelope = entry.envelope
        handler = self._registry.get(envelope.job_type)
        if handler is None:
            acked = await self._dispose_dlq(
                envelope=envelope,
                category=FailureCategory.UNSUPPORTED_JOB_TYPE,
                error=f"unsupported_job_type:{envelope.job_type}",
                now=current,
            )
            if acked:
                await self._transport.ack(
                    stream_name=self._stream_name,
                    group_name=self._group_name,
                    message_id=entry.message_id,
                )
            return acked

        # Step 1: Acquire durable lease in short DB transaction.
        claim_status = await self._acquire_lease(envelope=envelope, now=current)
        if claim_status == "already_terminal":
            self.metrics.duplicates_skipped += 1
            await self._transport.ack(
                stream_name=self._stream_name,
                group_name=self._group_name,
                message_id=entry.message_id,
            )
            return True
        if claim_status == "not_found":
            # Do not silently swallow jobs if DB state is temporarily missing.
            return False
        if claim_status == "not_claimed":
            # Another worker currently holds an active lease.
            return False

        # Step 2: Execute handler outside DB lease-acquisition transaction with deadline.
        attempt = await self._get_attempt(envelope.job_id)
        ctx = JobContext(
            job_id=envelope.job_id,
            worker_id=self.consumer_id,
            correlation_id=envelope.correlation_id,
            envelope=envelope,
            attempt=attempt,
        )
        try:
            async with self._session_factory() as session:
                outcome = await asyncio.wait_for(
                    handler(session, ctx),
                    timeout=self._job_timeout_seconds,
                )
                if outcome.status == "deferred":
                    # Keep durably queued for a later phase (e.g., Phase 8 ai.investigation).
                    await self._release_deferred(job_id=envelope.job_id, reason=outcome.reason)
                    await session.commit()
                    await self._transport.ack(
                        stream_name=self._stream_name,
                        group_name=self._group_name,
                        message_id=entry.message_id,
                    )
                    return True
                persisted = await self._mark_succeeded(
                    session=session,
                    job_id=envelope.job_id,
                    checkpoint=outcome.checkpoint,
                    now=datetime.now(tz=UTC),
                )
                if not persisted:
                    await session.rollback()
                    self.metrics.stale_commits_rejected += 1
                    return False
                await session.commit()
        except TimeoutError:
            disposed = await self._handle_failure(
                envelope=envelope,
                category=FailureCategory.CONNECTION_TIMEOUT,
                error="job_timeout_exceeded",
                retry_after=None,
                now=datetime.now(tz=UTC),
            )
            if disposed:
                await self._transport.ack(
                    stream_name=self._stream_name,
                    group_name=self._group_name,
                    message_id=entry.message_id,
                )
            return disposed
        except JobExecutionError as exc:
            disposed = await self._handle_failure(
                envelope=envelope,
                category=exc.category,
                error=str(exc)[:500],
                retry_after=exc.retry_after_seconds,
                now=datetime.now(tz=UTC),
            )
            if disposed:
                await self._transport.ack(
                    stream_name=self._stream_name,
                    group_name=self._group_name,
                    message_id=entry.message_id,
                )
            return disposed
        except asyncio.CancelledError:
            await self._release_for_retry(
                job_id=envelope.job_id,
                category=FailureCategory.TRANSIENT_REDIS,
                error="worker_shutdown_cancelled",
            )
            raise
        except Exception as exc:
            disposed = await self._handle_failure(
                envelope=envelope,
                category=FailureCategory.PERMANENT_PROVIDER,
                error=type(exc).__name__,
                retry_after=None,
                now=datetime.now(tz=UTC),
            )
            if disposed:
                await self._transport.ack(
                    stream_name=self._stream_name,
                    group_name=self._group_name,
                    message_id=entry.message_id,
                )
            return disposed

        self.metrics.jobs_succeeded += 1
        await self._transport.ack(
            stream_name=self._stream_name,
            group_name=self._group_name,
            message_id=entry.message_id,
        )
        return True

    async def poll_once(self) -> int:
        """Read and process one bounded batch of stream entries."""
        entries, malformed = await self._transport.read_group(
            stream_name=self._stream_name,
            group_name=self._group_name,
            consumer_name=self.consumer_id,
            count=self._read_count,
            block_ms=self._block_ms,
        )
        for msg_id, err_type in malformed:
            logger.warning(
                "Malformed stream message skipped and acked: id=%s err=%s",
                msg_id,
                err_type,
            )
            self.metrics.jobs_dlq += 1
            await self._transport.ack(
                stream_name=self._stream_name,
                group_name=self._group_name,
                message_id=msg_id,
            )

        async def _bounded(item: StreamEntry) -> bool:
            async with self._semaphore:
                return await self.process_entry(item)

        if not entries:
            return 0
        results = await asyncio.gather(*(_bounded(e) for e in entries), return_exceptions=False)
        return sum(1 for ok in results if ok)

    async def run_forever(self) -> None:
        """Initialize consumer group and process jobs until shutdown is requested."""
        await self._transport.ensure_group(
            stream_name=self._stream_name,
            group_name=self._group_name,
            start_id="0",
        )
        self.running = True
        try:
            while not self._stop_event.is_set():
                await self.poll_once()
        finally:
            self.running = False

    async def _acquire_lease(self, *, envelope: JobMessageEnvelope, now: datetime) -> str:
        async with self._session_factory() as session:
            repo = JobRepository(session)
            job = await repo.get_by_id(envelope.job_id)
            if job is None:
                return "not_found"
            if job.status in TERMINAL_JOB_STATUSES:
                return "already_terminal"
            if job.status == JobStatus.DLQ.value:
                return "already_terminal"
            claimed = await repo.claim_job_lease(
                job_id=envelope.job_id,
                worker_id=self.consumer_id,
                now=now,
                locked_until=compute_lease_expiry(now, lease_seconds=self._lease_seconds),
            )
            await session.commit()
            return "claimed" if claimed else "not_claimed"

    async def _get_attempt(self, job_id: Any) -> int:
        async with self._session_factory() as session:
            job = await session.get(JobRecord, job_id)
            return job.attempts if job is not None else 1

    async def _mark_succeeded(
        self,
        *,
        session: AsyncSession,
        job_id: Any,
        checkpoint: dict[str, Any] | None,
        now: datetime,
    ) -> bool:
        job = await session.get(JobRecord, job_id)
        if job is None:
            return False
        if not is_lease_valid(
            locked_by=job.locked_by,
            locked_until=job.locked_until,
            worker_id=self.consumer_id,
            now=now,
        ):
            return False
        job.status = JobStatus.SUCCEEDED.value
        job.locked_by = None
        job.locked_until = None
        job.completed_at = now
        job.error_category = None
        job.last_error = None
        if checkpoint is not None:
            merged = dict(job.checkpoint or {})
            merged.update(checkpoint)
            job.checkpoint = merged
        return True

    async def _release_deferred(self, *, job_id: Any, reason: str | None) -> None:
        async with self._session_factory() as session:
            job = await session.get(JobRecord, job_id)
            if job is not None and job.locked_by == self.consumer_id:
                job.status = JobStatus.QUEUED.value
                job.locked_by = None
                job.locked_until = None
                job.last_error = reason
            await session.commit()

    async def _release_for_retry(
        self, *, job_id: Any, category: FailureCategory, error: str
    ) -> None:
        async with self._session_factory() as session:
            job = await session.get(JobRecord, job_id)
            if job is not None and job.locked_by == self.consumer_id:
                job.status = JobStatus.QUEUED.value
                job.locked_by = None
                job.locked_until = None
                job.error_category = category.value
                job.last_error = error[:500]
            await session.commit()

    async def _handle_failure(
        self,
        *,
        envelope: JobMessageEnvelope,
        category: FailureCategory,
        error: str,
        retry_after: float | None,
        now: datetime,
    ) -> bool:
        async with self._session_factory() as session:
            job = await session.get(JobRecord, envelope.job_id)
            if job is None:
                return False
            if job.locked_by != self.consumer_id:
                self.metrics.stale_commits_rejected += 1
                return False
            job.locked_by = None
            job.locked_until = None
            job.error_category = category.value
            job.last_error = error[:500]
            if is_retryable(category) and job.attempts < job.max_attempts:
                delay = compute_retry_delay_seconds(job.attempts, retry_after_seconds=retry_after)
                job.status = JobStatus.RETRYING.value
                job.next_attempt_at = now + timedelta(seconds=delay)
                self.metrics.jobs_retried += 1
            else:
                job.status = JobStatus.DLQ.value
                job.completed_at = now
                self.metrics.jobs_dlq += 1
            await session.commit()
            return True

    async def _dispose_dlq(
        self,
        *,
        envelope: JobMessageEnvelope,
        category: FailureCategory,
        error: str,
        now: datetime,
    ) -> bool:
        async with self._session_factory() as session:
            job = await session.get(JobRecord, envelope.job_id)
            if job is None:
                return False
            job.status = JobStatus.DLQ.value
            job.locked_by = None
            job.locked_until = None
            job.error_category = category.value
            job.last_error = error[:500]
            job.completed_at = now
            self.metrics.jobs_dlq += 1
            await session.commit()
            return True


__all__ = ["AsyncWorker"]
