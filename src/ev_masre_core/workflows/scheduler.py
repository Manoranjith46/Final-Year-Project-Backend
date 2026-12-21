"""Durable database-backed scheduler for active monitoring watch sessions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ev_masre_core.persistence.enums import JobStatus, OutboxStatus, WatchStatus
from ev_masre_core.persistence.models.integrations import WatchCheckpoint, WatchSession
from ev_masre_core.persistence.models.workflow import JobRecord, OutboxEvent
from ev_masre_core.persistence.repositories.workflow import JobRepository, OutboxRepository
from ev_masre_core.workflows.contracts import CURRENT_MESSAGE_SCHEMA_VERSION, JobType
from ev_masre_core.workflows.streams import stream_name_for_env


@dataclass(frozen=True, slots=True)
class ScheduleResult:
    """Summary of one durable watch scheduler tick."""

    inspected: int
    scheduled: int
    skipped_in_flight: int
    skipped_not_due: int


def is_watch_due(
    *,
    poll_interval_sec: int,
    last_success_at: datetime | None,
    now: datetime,
) -> bool:
    """Return ``True`` if a watch has never run or its interval has elapsed."""
    if last_success_at is None:
        return True
    next_due = last_success_at + timedelta(seconds=max(5, poll_interval_sec))
    return now >= next_due


class WatchScheduler:
    """Discovers due active watches and enqueues bounded durable monitoring jobs.

    Prevents duplicate overlapping jobs for the same watch session and respects
    stopped/paused watch state without spawning uncontrolled background loops.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        environment: str,
        batch_size: int = 50,
    ) -> None:
        """Bind scheduler to database session factory and environment."""
        self._session_factory = session_factory
        self._environment = environment
        self._batch_size = max(1, min(batch_size, 200))

    async def schedule_due_watches(self, *, now: datetime | None = None) -> ScheduleResult:
        """Inspect active watches and atomically enqueue durable jobs + outbox events."""
        current = now or datetime.now(tz=UTC)
        inspected = 0
        scheduled = 0
        skipped_in_flight = 0
        skipped_not_due = 0

        async with self._session_factory() as session:
            stmt = (
                select(WatchSession)
                .where(WatchSession.status == WatchStatus.ACTIVE.value)
                .order_by(WatchSession.updated_at.asc())
                .limit(self._batch_size)
                .with_for_update(skip_locked=True)
            )
            watches = list((await session.execute(stmt)).scalars().all())
            inspected = len(watches)
            job_repo = JobRepository(session)
            outbox_repo = OutboxRepository(session)
            stream_name = stream_name_for_env(environment=self._environment, base_name="jobs")

            for watch in watches:
                cp_stmt = select(WatchCheckpoint).where(
                    WatchCheckpoint.watch_session_id == watch.id
                )
                checkpoint = (await session.execute(cp_stmt)).scalar_one_or_none()
                last_run = checkpoint.last_seen_at if checkpoint is not None else None
                if not is_watch_due(
                    poll_interval_sec=watch.poll_interval_sec,
                    last_success_at=last_run,
                    now=current,
                ):
                    skipped_not_due += 1
                    continue

                if await self._has_in_flight_job(session=session, watch_id=watch.id):
                    skipped_in_flight += 1
                    continue

                correlation_id = f"watch:{watch.id}:{int(current.timestamp())}"
                job = JobRecord(
                    workspace_id=watch.workspace_id,
                    job_type=JobType.MONITORING_ITERATION.value,
                    correlation_id=correlation_id,
                    status=JobStatus.QUEUED.value,
                    attempts=0,
                    max_attempts=3,
                    checkpoint={
                        "watch_id": str(watch.id),
                        "project_id": str(watch.project_id),
                        "scheduled_at": current.isoformat(),
                    },
                )
                await job_repo.add(job)
                outbox = OutboxEvent(
                    workspace_id=watch.workspace_id,
                    stream_name=stream_name,
                    event_type=JobType.MONITORING_ITERATION.value,
                    schema_version=CURRENT_MESSAGE_SCHEMA_VERSION,
                    aggregate_type="watch_session",
                    aggregate_id=watch.id,
                    payload={
                        "job_id": str(job.id),
                        "watch_id": str(watch.id),
                        "project_id": str(watch.project_id),
                        "scheduled_at": current.isoformat(),
                    },
                    correlation_id=correlation_id,
                    status=OutboxStatus.PENDING.value,
                    attempts=0,
                    available_at=current,
                )
                await outbox_repo.add(outbox)
                if checkpoint is not None:
                    checkpoint.last_seen_at = current
                scheduled += 1

            await session.commit()

        return ScheduleResult(
            inspected=inspected,
            scheduled=scheduled,
            skipped_in_flight=skipped_in_flight,
            skipped_not_due=skipped_not_due,
        )

    async def _has_in_flight_job(self, *, session: AsyncSession, watch_id: UUID) -> bool:
        stmt = select(JobRecord.id).where(
            JobRecord.job_type == JobType.MONITORING_ITERATION.value,
            JobRecord.status.in_(
                [JobStatus.QUEUED.value, JobStatus.RUNNING.value, JobStatus.RETRYING.value]
            ),
            JobRecord.checkpoint["watch_id"].astext == str(watch_id),
        )
        found = (await session.execute(stmt.limit(1))).scalar_one_or_none()
        return found is not None


__all__ = ["ScheduleResult", "WatchScheduler", "is_watch_due"]
