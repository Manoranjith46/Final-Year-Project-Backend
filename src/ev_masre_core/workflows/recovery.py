"""Crash recovery coordinator for expired job leases and stale Redis pending entries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ev_masre_core.persistence.enums import JobStatus
from ev_masre_core.persistence.models.workflow import JobRecord
from ev_masre_core.workflows.contracts import FailureCategory
from ev_masre_core.workflows.streams import RedisStreamsTransport


@dataclass(frozen=True, slots=True)
class RecoverySummary:
    """Counts from one recovery sweep."""

    reclaimed_stream_entries: int
    malformed_stream_entries: int
    expired_leases_requeued: int
    expired_leases_dlq: int


class RecoveryCoordinator:
    """Reclaims stale Redis PEL entries and recovers expired PostgreSQL job leases."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        transport: RedisStreamsTransport,
        stream_name: str,
        group_name: str,
        consumer_name: str,
        min_idle_ms: int = 120_000,
    ) -> None:
        """Initialize recovery coordinator."""
        self._session_factory = session_factory
        self._transport = transport
        self._stream_name = stream_name
        self._group_name = group_name
        self._consumer_name = consumer_name
        self._min_idle_ms = max(10_000, min_idle_ms)

    async def recover_expired_leases(
        self, *, now: datetime | None = None, limit: int = 50
    ) -> tuple[int, int]:
        """Requeue or dead-letter ``running`` jobs whose durable lease has expired."""
        current = now or datetime.now(tz=UTC)
        requeued = 0
        dlq = 0

        async with self._session_factory() as session:
            stmt = (
                select(JobRecord)
                .where(
                    JobRecord.status == JobStatus.RUNNING.value,
                    JobRecord.locked_until <= current,
                )
                .order_by(JobRecord.locked_until.asc())
                .limit(max(1, min(limit, 200)))
                .with_for_update(skip_locked=True)
            )
            jobs = list((await session.execute(stmt)).scalars().all())
            for job in jobs:
                job.locked_by = None
                job.locked_until = None
                if job.attempts >= job.max_attempts:
                    job.status = JobStatus.DLQ.value
                    job.error_category = FailureCategory.EXHAUSTED_RETRIES.value
                    job.last_error = "lease_expired_max_attempts_reached"
                    dlq += 1
                else:
                    job.status = JobStatus.QUEUED.value
                    job.error_category = FailureCategory.CONNECTION_TIMEOUT.value
                    job.last_error = "lease_expired_requeued"
                    requeued += 1
            await session.commit()

        return requeued, dlq

    async def reclaim_stale_stream_entries(self, *, count: int = 20) -> tuple[int, int]:
        """Use Redis 7 ``XAUTOCLAIM`` to inspect and reclaim idle pending messages."""
        entries, malformed = await self._transport.autoclaim_stale(
            stream_name=self._stream_name,
            group_name=self._group_name,
            consumer_name=self._consumer_name,
            min_idle_ms=self._min_idle_ms,
            count=count,
        )
        return len(entries), len(malformed)

    async def run_sweep(self, *, now: datetime | None = None) -> RecoverySummary:
        """Execute both durable lease recovery and Redis pending-entry reclamation."""
        requeued, dlq = await self.recover_expired_leases(now=now)
        reclaimed, malformed = await self.reclaim_stale_stream_entries()
        return RecoverySummary(
            reclaimed_stream_entries=reclaimed,
            malformed_stream_entries=malformed,
            expired_leases_requeued=requeued,
            expired_leases_dlq=dlq,
        )


__all__ = ["RecoveryCoordinator", "RecoverySummary"]
