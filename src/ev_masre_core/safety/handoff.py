"""Phase 10 execution authorization handoff contract and eligibility validator."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from ev_masre_core.persistence.enums import ApprovalStatus, RemediationStatus
from ev_masre_core.safety.action_catalog import compute_canonical_params_hash


@dataclass(frozen=True, slots=True)
class ExecutionAuthorizationHandoff:
    """Internal authorization record prepared for Phase 10 (never executes in Phase 9)."""

    proposal_id: UUID
    approval_request_id: UUID
    approver_id: UUID
    workspace_id: UUID
    incident_id: UUID
    investigation_id: UUID | None
    integration_id: UUID | None
    action_type: str
    target_service: str
    parameters: dict[str, Any]
    params_hash: str
    policy_id: UUID
    policy_version: int
    expires_at: datetime
    idempotency_key: str
    correlation_id: str
    execution_status: str = "pending_phase_10"


@dataclass(frozen=True, slots=True)
class EligibilityCheckResult:
    """Fail-closed result returned by :func:`validate_execution_eligibility`."""

    eligible: bool
    reasons: list[str] = field(default_factory=list)


def validate_execution_eligibility(
    *,
    handoff: ExecutionAuthorizationHandoff,
    current_approval_status: str,
    current_proposal_status: str,
    current_action_type: str,
    current_target_service: str,
    current_parameters: dict[str, Any],
    current_policy_active: bool,
    current_policy_version: int,
    integration_active: bool,
    has_action_permission: bool,
    incident_open: bool,
    already_consumed: bool = False,
    now: datetime | None = None,
) -> EligibilityCheckResult:
    """Re-verify every safety precondition immediately before future Phase 10 execution."""
    current_time = now or datetime.now(tz=UTC)
    reasons: list[str] = []

    if already_consumed:
        reasons.append("approval_already_consumed")
    if current_approval_status != ApprovalStatus.APPROVED.value:
        reasons.append(f"approval_not_approved:{current_approval_status}")
    if current_time >= handoff.expires_at:
        reasons.append("approval_expired")
    if current_proposal_status not in {
        RemediationStatus.APPROVED.value,
        RemediationStatus.AWAITING_APPROVAL.value,
    }:
        reasons.append(f"proposal_not_eligible:{current_proposal_status}")

    recomputed = compute_canonical_params_hash(
        action_type=current_action_type,
        target_service=current_target_service,
        parameters=current_parameters,
    )
    if recomputed != handoff.params_hash:
        reasons.append("proposal_binding_mismatch")
    if not current_policy_active or current_policy_version != handoff.policy_version:
        reasons.append("policy_stale_or_inactive")
    if not integration_active:
        reasons.append("integration_inactive")
    if not has_action_permission:
        reasons.append("missing_integration_action_permission")
    if not incident_open:
        reasons.append("incident_not_open")

    return EligibilityCheckResult(eligible=len(reasons) == 0, reasons=reasons)


__all__ = [
    "EligibilityCheckResult",
    "ExecutionAuthorizationHandoff",
    "validate_execution_eligibility",
]
