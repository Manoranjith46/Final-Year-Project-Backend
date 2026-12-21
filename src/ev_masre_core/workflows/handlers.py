"""Typed job handler registry and Phase 7 operational job handlers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.workflows.contracts import FailureCategory, JobMessageEnvelope, JobType


class JobExecutionError(Exception):
    """Typed job handler failure carrying retry classification metadata."""

    def __init__(
        self,
        message: str,
        *,
        category: FailureCategory,
        retry_after_seconds: float | None = None,
    ) -> None:
        """Store failure classification without exposing sensitive payloads."""
        super().__init__(message)
        self.category = category
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True, slots=True)
class JobContext:
    """Execution context supplied to typed job handlers."""

    job_id: UUID
    worker_id: str
    correlation_id: str
    envelope: JobMessageEnvelope
    attempt: int


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """Explicit outcome returned by a job handler."""

    status: str  # "succeeded" | "deferred"
    checkpoint: dict[str, Any] | None = None
    reason: str | None = None


JobHandler = Callable[[AsyncSession, JobContext], Awaitable[JobOutcome]]


class JobHandlerRegistry:
    """Strict allowlist mapping ``JobType`` values to typed async handler callables.

    Never executes arbitrary function names, shell commands, or code from messages.
    """

    def __init__(self) -> None:
        """Initialize an empty registry."""
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: JobType | str, handler: JobHandler) -> None:
        """Register a handler for a specific job type (rejects duplicates)."""
        key = job_type.value if isinstance(job_type, JobType) else str(job_type)
        if key in self._handlers:
            raise ValueError(f"Handler already registered for job_type '{key}'.")
        self._handlers[key] = handler

    def get(self, job_type: str) -> JobHandler | None:
        """Look up a registered handler by job type."""
        return self._handlers.get(job_type)

    def registered_types(self) -> tuple[str, ...]:
        """Return sorted list of registered job type names."""
        return tuple(sorted(self._handlers.keys()))


async def defer_ai_investigation_handler(_session: AsyncSession, _ctx: JobContext) -> JobOutcome:
    """Keep ``ai.investigation`` jobs durably pending during Phase 7.

    Phase 8 will replace this with the private ``/internal/v1`` AI service adapter.
    """
    return JobOutcome(
        status="deferred",
        reason="ai_investigation_deferred_to_phase_8",
    )


def build_default_registry(
    *,
    monitoring_handler: JobHandler | None = None,
    watch_activate_handler: JobHandler | None = None,
    watch_deactivate_handler: JobHandler | None = None,
    event_process_handler: JobHandler | None = None,
    evidence_collect_handler: JobHandler | None = None,
) -> JobHandlerRegistry:
    """Build a registry with explicit handlers and deferred ``ai.investigation``."""
    registry = JobHandlerRegistry()
    if monitoring_handler is not None:
        registry.register(JobType.MONITORING_ITERATION, monitoring_handler)
    if watch_activate_handler is not None:
        registry.register(JobType.WATCH_ACTIVATE, watch_activate_handler)
    if watch_deactivate_handler is not None:
        registry.register(JobType.WATCH_DEACTIVATE, watch_deactivate_handler)
    if event_process_handler is not None:
        registry.register(JobType.EVENT_PROCESS, event_process_handler)
    if evidence_collect_handler is not None:
        registry.register(JobType.EVIDENCE_COLLECT, evidence_collect_handler)
    registry.register(JobType.AI_INVESTIGATION_PENDING, defer_ai_investigation_handler)
    return registry


__all__ = [
    "JobContext",
    "JobExecutionError",
    "JobHandler",
    "JobHandlerRegistry",
    "JobOutcome",
    "build_default_registry",
    "defer_ai_investigation_handler",
]
