"""Bounded single-iteration monitoring execution foundation (no background loops)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from ev_masre_core.incidents.detection import (
    DetectionEngine,
    DetectionOutcome,
    DetectionResult,
    DetectionRule,
)
from ev_masre_core.integrations.permissions import validate_service_in_scope
from ev_masre_core.observability.normalization import NormalizedObservation
from ev_masre_core.persistence.enums import WatchStatus
from ev_masre_core.persistence.models.integrations import WatchEvent, WatchSession
from ev_masre_core.persistence.unit_of_work import UnitOfWork

CollectorFn = Callable[
    [WatchSession, datetime, datetime],
    Awaitable[Sequence[NormalizedObservation]],
]


@dataclass(frozen=True, slots=True)
class MonitoringIterationResult:
    """Explicit outcome of one bounded monitoring iteration."""

    outcome: Literal["completed", "skipped_stopped", "skipped_revoked", "failed"]
    window_start: datetime
    window_end: datetime
    observations_count: int = 0
    detection_results: list[DetectionResult] = field(default_factory=list)
    breached_rules: list[DetectionResult] = field(default_factory=list)
    error_message: str | None = None


class MonitoringRunner:
    """Executes exactly one bounded watch iteration (invoked by Phase 7 workers or tests)."""

    def __init__(self, *, detection_engine: DetectionEngine | None = None) -> None:
        """Initialize runner with deterministic detection engine."""
        self._engine = detection_engine or DetectionEngine()

    async def run_once(
        self,
        uow: UnitOfWork,
        *,
        watch: WatchSession,
        collector: CollectorFn,
        rules: Sequence[DetectionRule],
        now: datetime | None = None,
    ) -> MonitoringIterationResult:
        """Run a single bounded collection -> normalize -> evaluate -> checkpoint cycle.

        Does NOT hold database transactions open across the external ``collector`` call,
        and never advances checkpoints if collection or processing fails.
        """
        current = now or datetime.now(tz=UTC)
        checkpoint = await uow.watches.get_checkpoint(
            workspace_id=watch.workspace_id,
            watch_session_id=watch.id,
        )
        window_start = (
            checkpoint.last_success_at
            if checkpoint is not None and checkpoint.last_success_at is not None
            else current - timedelta(seconds=max(watch.poll_interval_sec, 60))
        )

        if watch.status == WatchStatus.STOPPED.value:
            return MonitoringIterationResult(
                outcome="skipped_stopped",
                window_start=window_start,
                window_end=current,
            )

        integration = await uow.integrations.get_by_id(
            workspace_id=watch.workspace_id,
            integration_id=watch.integration_id,
        )
        if integration is None or not integration.is_enabled:
            return MonitoringIterationResult(
                outcome="skipped_revoked",
                window_start=window_start,
                window_end=current,
                error_message="Integration disabled or unavailable.",
            )
        validate_service_in_scope(integration.scoped_resources, watch.service_name)

        try:
            observations = list(await collector(watch, window_start, current))
        except Exception as exc:
            if checkpoint is not None:
                checkpoint.consecutive_failures += 1
                checkpoint.last_seen_at = current
            await uow.watches.append_event(
                WatchEvent(
                    workspace_id=watch.workspace_id,
                    watch_session_id=watch.id,
                    event_type="watch.iteration_failed",
                    payload={"error_type": type(exc).__name__},
                    occurred_at=current,
                )
            )
            await uow.commit()
            return MonitoringIterationResult(
                outcome="failed",
                window_start=window_start,
                window_end=current,
                error_message=type(exc).__name__,
            )

        # Revalidate watch state before advancing checkpoint or committing results.
        if watch.status == WatchStatus.STOPPED.value:
            return MonitoringIterationResult(
                outcome="skipped_stopped",
                window_start=window_start,
                window_end=current,
            )

        results = self._engine.evaluate_all(rules, observations, evaluated_at=current)
        breached = [r for r in results if r.outcome is DetectionOutcome.BREACHED]

        if checkpoint is not None:
            checkpoint.last_seen_at = current
            checkpoint.last_success_at = current
            checkpoint.consecutive_failures = 0
            checkpoint.cursor_value = current.isoformat()

        await uow.watches.append_event(
            WatchEvent(
                workspace_id=watch.workspace_id,
                watch_session_id=watch.id,
                event_type="watch.iteration_completed",
                payload={
                    "observations_count": len(observations),
                    "breached_count": len(breached),
                },
                occurred_at=current,
            )
        )
        await uow.commit()
        return MonitoringIterationResult(
            outcome="completed",
            window_start=window_start,
            window_end=current,
            observations_count=len(observations),
            detection_results=results,
            breached_rules=breached,
        )
