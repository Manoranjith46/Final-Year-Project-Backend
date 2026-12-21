"""Remediation orchestration, final authorization gate, and recovery integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.enums import (
    AuditOutcome,
    IncidentStatus,
    JobStatus,
    OutboxStatus,
    RecoveryCheckStatus,
    RemediationStatus,
)
from ev_masre_core.persistence.models.incidents import Incident, IncidentEvent
from ev_masre_core.persistence.models.safety import (
    ExecutionAttempt,
    RecoveryCheck,
    RemediationAction,
)
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord, OutboxEvent
from ev_masre_core.persistence.repositories.safety import RemediationRepository
from ev_masre_core.persistence.repositories.workflow import (
    AuditRepository,
    JobRepository,
    OutboxRepository,
)
from ev_masre_core.remediation.executor import (
    AuthorizedExecutionContext,
    ExecutionResult,
    ExecutionStatus,
    ExecutorRegistry,
    validate_execution_request,
)
from ev_masre_core.remediation.recovery import (
    RecoveryCriteria,
    RecoveryEvaluation,
    TelemetrySample,
    evaluate_recovery_criteria,
)
from ev_masre_core.safety.handoff import (
    ExecutionAuthorizationHandoff,
    validate_execution_eligibility,
)
from ev_masre_core.shared.errors import ConflictError, ForbiddenError, NotFoundError
from ev_masre_core.workflows.contracts import CURRENT_MESSAGE_SCHEMA_VERSION
from ev_masre_core.workflows.streams import stream_name_for_env


@dataclass(slots=True)
class RemediationMetricsSnapshot:
    """Actual low-cardinality remediation & recovery counters."""

    attempts: int = 0
    accepted_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    uncertain_count: int = 0
    recovery_passed: int = 0
    recovery_failed: int = 0


class RemediationService:
    """Coordinates authorized remediation requests, execution claims, and recovery checks."""

    def __init__(
        self,
        *,
        executor_registry: ExecutorRegistry | None = None,
        environment: str = "development",
    ) -> None:
        """Initialize service with strict executor allowlist (empty by default)."""
        self._registry = executor_registry or ExecutorRegistry()
        self._environment = environment

    async def list_remediations(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        incident_id: UUID | None = None,
        status_filter: str | None = None,
    ) -> list[RemediationAction]:
        """List remediation actions strictly scoped to ``workspace_id``."""
        stmt = select(RemediationAction).where(RemediationAction.workspace_id == workspace_id)
        if incident_id is not None:
            stmt = stmt.where(RemediationAction.incident_id == incident_id)
        if status_filter:
            stmt = stmt.where(RemediationAction.status == status_filter)
        stmt = stmt.order_by(RemediationAction.created_at.desc())
        return list((await session.execute(stmt)).scalars().all())

    async def get_remediation(
        self, session: AsyncSession, *, workspace_id: UUID, remediation_id: UUID
    ) -> RemediationAction:
        """Fetch a remediation action strictly scoped to ``workspace_id``."""
        action = await RemediationRepository(session).get_action(
            workspace_id=workspace_id, remediation_action_id=remediation_id
        )
        if action is None:
            raise NotFoundError("Remediation action not found.", code="remediation_not_found")
        return action

    async def request_execution(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        remediation_id: UUID,
        actor_id: UUID,
        correlation_id: str,
    ) -> JobRecord:
        """Enqueue a durable remediation execution job (returns ``202``, never executes inline)."""
        action = await self.get_remediation(
            session, workspace_id=workspace_id, remediation_id=remediation_id
        )
        if action.status != RemediationStatus.APPROVED.value:
            raise ConflictError(
                f"Remediation cannot execute from status '{action.status}'; "
                "valid human approval required.",
                code="remediation_not_approved",
            )
        now = datetime.now(tz=UTC)
        job = JobRecord(
            workspace_id=workspace_id,
            job_type="remediation.execute",
            correlation_id=correlation_id or str(action.id),
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=1,  # Never blindly retry mutating operations!
            checkpoint={"remediation_id": str(action.id), "actor_id": str(actor_id)},
        )
        await JobRepository(session).add(job)
        await OutboxRepository(session).add(
            OutboxEvent(
                workspace_id=workspace_id,
                stream_name=stream_name_for_env(environment=self._environment, base_name="jobs"),
                event_type="remediation.execute",
                schema_version=CURRENT_MESSAGE_SCHEMA_VERSION,
                aggregate_type="remediation_action",
                aggregate_id=action.id,
                payload={"job_id": str(job.id), "remediation_id": str(action.id)},
                correlation_id=correlation_id or str(action.id),
                status=OutboxStatus.PENDING.value,
                attempts=0,
                available_at=now,
            )
        )
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="remediation.execution_requested",
                resource_type="remediation_action",
                resource_id=action.id,
                correlation_id=correlation_id or str(action.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"job_id": str(job.id), "status": action.status},
                occurred_at=now,
            )
        )
        return job

    async def cancel_remediation(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        remediation_id: UUID,
        actor_id: UUID,
        correlation_id: str,
    ) -> tuple[RemediationAction, bool]:
        """Cancel locally if not yet executing; report uncertainty if already dispatched."""
        action = await self.get_remediation(
            session, workspace_id=workspace_id, remediation_id=remediation_id
        )
        if action.status in {
            RemediationStatus.EXECUTING.value,
            RemediationStatus.VERIFYING_RECOVERY.value,
        }:
            return action, False  # Cannot claim external reversal once dispatched.
        if action.status in {
            RemediationStatus.SUCCEEDED.value,
            RemediationStatus.CANCELLED.value,
        }:
            raise ConflictError(
                f"Cannot cancel remediation in terminal status '{action.status}'.",
                code="invalid_cancellation_state",
            )
        action.status = RemediationStatus.CANCELLED.value
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="remediation.cancelled",
                resource_type="remediation_action",
                resource_id=action.id,
                correlation_id=correlation_id or str(action.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"external_reversal_claimed": False},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        await session.flush()
        return action, True

    async def execute_authorized_action(
        self,
        session: AsyncSession,
        *,
        action: RemediationAction,
        handoff: ExecutionAuthorizationHandoff,
        current_approval_status: str,
        current_policy_active: bool,
        current_policy_version: int,
        integration_active: bool,
        has_action_permission: bool,
        incident_open: bool,
        attempt_number: int = 1,
        now: datetime | None = None,
    ) -> ExecutionResult:
        """Execute final safety gate, claim atomically, and invoke registered executor.

        Never retries ambiguous/uncertain external outcomes blindly.
        """
        current = now or datetime.now(tz=UTC)
        eligibility = validate_execution_eligibility(
            handoff=handoff,
            current_approval_status=current_approval_status,
            current_proposal_status=action.status,
            current_action_type=action.action_type,
            current_target_service=action.target_service,
            current_parameters=dict(action.parameters or {}),
            current_policy_active=current_policy_active,
            current_policy_version=current_policy_version,
            integration_active=integration_active,
            has_action_permission=has_action_permission,
            incident_open=incident_open,
            already_consumed=action.executed_at is not None,
            now=current,
        )
        if not eligibility.eligible:
            await AuditRepository(session).append(
                AuditEvent(
                    workspace_id=action.workspace_id,
                    actor_type="system",
                    action="remediation.authorization_denied",
                    resource_type="remediation_action",
                    resource_id=action.id,
                    correlation_id=handoff.correlation_id,
                    outcome=AuditOutcome.DENIED.value,
                    event_metadata={"reasons": eligibility.reasons},
                    occurred_at=current,
                )
            )
            raise ForbiddenError(
                "Final pre-execution authorization check failed.",
                code="execution_authorization_denied",
                details={"reasons": eligibility.reasons},
            )

        try:
            provider_type, validated_params = validate_execution_request(
                action_type=action.action_type,
                target_service=action.target_service,
                parameters=dict(action.parameters or {}),
            )
        except ValueError as exc:
            raise ForbiddenError(str(exc), code="invalid_action_request") from exc

        executor = self._registry.resolve(
            action_type=action.action_type, provider_type=provider_type
        )
        if executor is None:
            raise ConflictError(
                f"No approved executor registered for '{action.action_type}' ({provider_type}).",
                code="executor_not_implemented",
            )

        # Persist execution intent and atomic claim BEFORE external call.
        action.status = RemediationStatus.EXECUTING.value
        attempt = ExecutionAttempt(
            workspace_id=action.workspace_id,
            remediation_action_id=action.id,
            attempt_number=attempt_number,
            status=ExecutionStatus.RUNNING.value,
            started_at=current,
        )
        session.add(attempt)
        await session.flush()

        ctx = AuthorizedExecutionContext(
            remediation_id=action.id,
            attempt_number=attempt_number,
            workspace_id=action.workspace_id,
            incident_id=action.incident_id,
            approval_request_id=handoff.approval_request_id,
            approver_id=handoff.approver_id,
            policy_id=handoff.policy_id,
            policy_version=handoff.policy_version,
            integration_id=handoff.integration_id,
            action_type=action.action_type,
            provider_type=provider_type,
            target_service=action.target_service,
            parameters=validated_params,
            params_hash=handoff.params_hash,
            idempotency_key=handoff.idempotency_key,
            correlation_id=handoff.correlation_id,
            authorized_at=current,
        )
        try:
            result = await executor.execute(ctx)
        except TimeoutError:
            # Ambiguous outcome — NEVER blindly retry mutating action.
            result = ExecutionResult(
                status=ExecutionStatus.UNCERTAIN,
                error_code="provider_timeout_uncertain",
                message="Provider call timed out after dispatch; manual reconciliation required.",
            )
        except Exception as exc:
            result = ExecutionResult(
                status=ExecutionStatus.FAILED,
                error_code=type(exc).__name__,
                message="External executor raised an error.",
            )

        ended = datetime.now(tz=UTC)
        attempt.status = result.status.value
        attempt.outcome = dict(result.raw_outcome)
        attempt.error_code = result.error_code
        attempt.error_message = result.message[:500] if result.message else None
        attempt.ended_at = ended
        action.executed_at = ended
        action.result = {
            "status": result.status.value,
            "external_operation_id": result.external_operation_id,
            "message": result.message,
        }
        if result.status in {ExecutionStatus.ACCEPTED, ExecutionStatus.COMPLETED}:
            # Acceptance or completion moves to VERIFYING_RECOVERY — NEVER directly RESOLVED!
            action.status = RemediationStatus.VERIFYING_RECOVERY.value
        else:
            action.status = RemediationStatus.EXECUTION_FAILED.value

        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=action.workspace_id,
                actor_type="system",
                action=f"remediation.{result.status.value}",
                resource_type="remediation_action",
                resource_id=action.id,
                correlation_id=handoff.correlation_id,
                outcome=(
                    AuditOutcome.SUCCESS.value
                    if result.status in {ExecutionStatus.ACCEPTED, ExecutionStatus.COMPLETED}
                    else AuditOutcome.FAILURE.value
                ),
                event_metadata={
                    "attempt_number": attempt_number,
                    "external_operation_id": result.external_operation_id,
                    "error_code": result.error_code,
                    "incident_resolved": False,
                },
                occurred_at=ended,
            )
        )
        await session.flush()
        return result

    async def record_recovery_check(
        self,
        session: AsyncSession,
        *,
        action: RemediationAction,
        incident: Incident,
        criteria: RecoveryCriteria,
        samples: list[TelemetrySample],
        check_type: str = "telemetry_health",
        deadline_exceeded: bool = False,
        correlation_id: str = "",
        now: datetime | None = None,
    ) -> RecoveryEvaluation:
        """Independently verify recovery; resolve incident ONLY when evidence passes."""
        current = now or datetime.now(tz=UTC)
        evaluation = evaluate_recovery_criteria(
            criteria=criteria,
            samples=samples,
            now=current,
            deadline_exceeded=deadline_exceeded,
        )
        check_row = RecoveryCheck(
            workspace_id=action.workspace_id,
            incident_id=incident.id,
            remediation_action_id=action.id,
            check_type=check_type,
            status=evaluation.status.value,
            criteria={
                "max_error_rate": criteria.max_error_rate,
                "max_latency_ms": criteria.max_latency_ms,
                "min_samples": criteria.min_samples,
                "required_healthy_ratio": criteria.required_healthy_ratio,
            },
            observed_metrics={
                "passed_samples": evaluation.passed_samples,
                "total_fresh_samples": evaluation.total_fresh_samples,
                "stale_samples_ignored": evaluation.stale_samples_ignored,
                "reasons": evaluation.reasons,
                **evaluation.observed_summary,
            },
            checked_at=current,
        )
        await RemediationRepository(session).append_recovery_check(check_row)

        if evaluation.status is RecoveryCheckStatus.PASSED:
            action.status = RemediationStatus.SUCCEEDED.value
            incident.status = IncidentStatus.RESOLVED.value
            incident.resolved_at = current
            event_type = "recovery.verified_incident_resolved"
        else:
            action.status = RemediationStatus.RECOVERY_FAILED.value
            incident.status = IncidentStatus.NEEDS_ATTENTION.value
            event_type = "recovery.failed_escalated"

        session.add(
            IncidentEvent(
                workspace_id=action.workspace_id,
                incident_id=incident.id,
                event_type=event_type,
                actor_type="system",
                payload={
                    "remediation_action_id": str(action.id),
                    "recovery_status": evaluation.status.value,
                    "reasons": evaluation.reasons,
                },
                occurred_at=current,
            )
        )
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=action.workspace_id,
                actor_type="system",
                action=event_type,
                resource_type="remediation_action",
                resource_id=action.id,
                correlation_id=correlation_id or str(action.id),
                outcome=(
                    AuditOutcome.SUCCESS.value
                    if evaluation.status is RecoveryCheckStatus.PASSED
                    else AuditOutcome.FAILURE.value
                ),
                event_metadata={"recovery_status": evaluation.status.value},
                occurred_at=current,
            )
        )
        await session.flush()
        return evaluation


def serialize_remediation(action: RemediationAction) -> dict[str, Any]:
    """Serialize a remediation action row safely."""
    return {
        "id": str(action.id),
        "workspace_id": str(action.workspace_id),
        "incident_id": str(action.incident_id),
        "investigation_id": str(action.investigation_id) if action.investigation_id else None,
        "action_type": action.action_type,
        "target_service": action.target_service,
        "risk_level": action.risk_level,
        "requires_human_approval": action.requires_human_approval,
        "status": action.status,
        "origin": action.origin,
        "params_hash": action.params_hash,
        "executed_at": action.executed_at.isoformat() if action.executed_at else None,
        "result": action.result,
    }


__all__ = [
    "RemediationMetricsSnapshot",
    "RemediationService",
    "serialize_remediation",
]
