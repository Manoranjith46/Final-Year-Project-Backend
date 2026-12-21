"""Low-cardinality workflow & worker observability snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class WorkflowMetricsSnapshot:
    """Point-in-time operational metrics (zero sensitive or unbounded labels)."""

    recorded_at: datetime
    pending_outbox_count: int = 0
    queued_jobs_count: int = 0
    running_jobs_count: int = 0
    retrying_jobs_count: int = 0
    dlq_jobs_count: int = 0
    redis_pending_count: int | None = None
    active_worker_heartbeat: datetime | None = None


@dataclass(slots=True)
class WorkerCounters:
    """Mutable low-cardinality execution counters maintained per worker instance."""

    jobs_succeeded: int = 0
    jobs_retried: int = 0
    jobs_dlq: int = 0
    duplicates_skipped: int = 0
    stale_commits_rejected: int = 0
