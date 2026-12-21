"""Durable job state machine and lease/fencing ownership helpers."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from ev_masre_core.persistence.enums import JobStatus
from ev_masre_core.shared.errors import ConflictError

_ALLOWED_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    JobStatus.QUEUED.value: frozenset(
        {JobStatus.RUNNING.value, JobStatus.CANCELLED.value, JobStatus.DLQ.value}
    ),
    JobStatus.RUNNING.value: frozenset(
        {
            JobStatus.SUCCEEDED.value,
            JobStatus.RETRYING.value,
            JobStatus.DLQ.value,
            JobStatus.CANCELLED.value,
            JobStatus.QUEUED.value,  # reclaimed after lease expiry
        }
    ),
    JobStatus.RETRYING.value: frozenset(
        {
            JobStatus.QUEUED.value,
            JobStatus.RUNNING.value,
            JobStatus.DLQ.value,
            JobStatus.CANCELLED.value,
        }
    ),
    JobStatus.SUCCEEDED.value: frozenset(),
    JobStatus.DLQ.value: frozenset({JobStatus.QUEUED.value}),  # explicit operator replay only
    JobStatus.CANCELLED.value: frozenset(),
}

TERMINAL_JOB_STATUSES = frozenset({JobStatus.SUCCEEDED.value, JobStatus.CANCELLED.value})


def validate_job_transition(current: str, target: str) -> None:
    """Validate job status transition or raise ``409 Conflict``."""
    allowed = _ALLOWED_JOB_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise ConflictError(
            f"Invalid job transition from '{current}' to '{target}'.",
            code="invalid_job_transition",
        )


def is_lease_valid(
    *,
    locked_by: str | None,
    locked_until: datetime | None,
    worker_id: str,
    now: datetime,
) -> bool:
    """Confirm worker still owns an unexpired durable lease (fencing check)."""
    if locked_by != worker_id:
        return False
    if locked_until is None:
        return False
    return locked_until > now


def compute_lease_expiry(now: datetime, *, lease_seconds: int = 120) -> datetime:
    """Compute bounded lease expiration timestamp in UTC."""
    return now + timedelta(seconds=max(lease_seconds, 10))


def build_worker_consumer_id(*, hostname: str, pid: int, instance_id: UUID) -> str:
    """Create a deterministic, non-sensitive worker/consumer identity string."""
    return f"worker-{hostname}-{pid}-{instance_id.hex[:8]}"
