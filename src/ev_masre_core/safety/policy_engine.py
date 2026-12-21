"""Pure, deterministic, deny-by-default policy evaluation engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ev_masre_core.persistence.enums import PolicyDecisionOutcome
from ev_masre_core.safety.action_catalog import validate_allowlisted_action
from ev_masre_core.safety.risk import RISK_RANK, classify_action_risk


class PolicyRules(BaseModel):
    """Restricted, typed policy rule representation (no eval/scripts allowed)."""

    model_config = ConfigDict(extra="forbid")

    denied_action_types: list[str] = Field(default_factory=list)
    allowed_environments: list[str] = Field(
        default_factory=lambda: ["development", "staging", "production"]
    )
    allowed_targets: list[str] = Field(default_factory=list)
    max_risk_level: str = Field(default="high")
    required_verification_verdicts: list[str] = Field(default_factory=lambda: ["verified"])
    require_evidence: bool = True
    require_human_approval: bool = True  # Must stay True — cannot be disabled by clients.


@dataclass(frozen=True, slots=True)
class PolicySnapshot:
    """Immutable snapshot of an active workspace policy for pure evaluation."""

    policy_id: UUID
    version: int
    is_active: bool
    allowed_action_types: frozenset[str]
    rules: PolicyRules
    required_approvals: int = 1
    approval_ttl_sec: int = 900


@dataclass(frozen=True, slots=True)
class PolicyEvaluationInput:
    """Validated inputs supplied to the deterministic policy engine."""

    workspace_id: UUID
    action_type: str
    target_service: str
    parameters: dict[str, Any]
    environment: str = "production"
    integration_active: bool = True
    has_action_permission: bool = True
    target_in_scope: bool = True
    has_valid_evidence: bool = True
    verification_verdict: str | None = "verified"
    investigation_status: str = "completed"


@dataclass(frozen=True, slots=True)
class PolicyEvaluationResult:
    """Deterministic policy decision with explicit reasons and approval metadata."""

    outcome: PolicyDecisionOutcome
    risk_level: str
    requires_human_approval: bool
    matched_policy_id: UUID | None
    matched_policy_version: int | None
    required_approvals: int
    approval_ttl_sec: int
    reasons: list[str] = field(default_factory=list)
    evaluated_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))


def evaluate_policy(
    inp: PolicyEvaluationInput,
    policies: list[PolicySnapshot],
) -> PolicyEvaluationResult:
    """Evaluate action eligibility deterministically with deny-by-default precedence.

    Precedence:
    1. Action catalog & strict parameter validation (unknown/unsafe -> ``deny``).
    2. Preconditions: integration active, ACTION permission, target in scope.
    3. Active policy matching; missing applicable policy -> ``deny``.
    4. Any explicit deny in ANY applicable policy overrides permissive rules.
    5. Mandatory human approval invariant: always ``require_approval`` when allowed.
    """
    now = datetime.now(tz=UTC)
    try:
        definition, _validated = validate_allowlisted_action(
            action_type=inp.action_type,
            target_service=inp.target_service,
            parameters=inp.parameters,
        )
    except ValueError as exc:
        return PolicyEvaluationResult(
            outcome=PolicyDecisionOutcome.DENY,
            risk_level="high",
            requires_human_approval=True,
            matched_policy_id=None,
            matched_policy_version=None,
            required_approvals=1,
            approval_ttl_sec=900,
            reasons=[f"action_catalog_rejected:{exc}"],
            evaluated_at=now,
        )

    risk_level = classify_action_risk(
        base_risk_level=definition.base_risk_level,
        environment=inp.environment,
        verification_verdict=inp.verification_verdict,
        has_valid_evidence=inp.has_valid_evidence,
    )

    precondition_failures: list[str] = []
    if not inp.integration_active:
        precondition_failures.append("integration_inactive")
    if not inp.has_action_permission:
        precondition_failures.append("missing_integration_action_permission")
    if not inp.target_in_scope:
        precondition_failures.append("target_outside_integration_scope")
    if inp.investigation_status not in {"completed", "partial"}:
        precondition_failures.append(f"ineligible_investigation_status:{inp.investigation_status}")
    if precondition_failures:
        return PolicyEvaluationResult(
            outcome=PolicyDecisionOutcome.DENY,
            risk_level=risk_level,
            requires_human_approval=True,
            matched_policy_id=None,
            matched_policy_version=None,
            required_approvals=1,
            approval_ttl_sec=900,
            reasons=precondition_failures,
            evaluated_at=now,
        )

    active = [p for p in policies if p.is_active]
    if not active:
        return PolicyEvaluationResult(
            outcome=PolicyDecisionOutcome.DENY,
            risk_level=risk_level,
            requires_human_approval=True,
            matched_policy_id=None,
            matched_policy_version=None,
            required_approvals=1,
            approval_ttl_sec=900,
            reasons=["no_active_policy"],
            evaluated_at=now,
        )

    # Explicit deny in ANY active policy overrides all permissive rules.
    for pol in active:
        if inp.action_type in pol.rules.denied_action_types:
            return PolicyEvaluationResult(
                outcome=PolicyDecisionOutcome.DENY,
                risk_level=risk_level,
                requires_human_approval=True,
                matched_policy_id=pol.policy_id,
                matched_policy_version=pol.version,
                required_approvals=pol.required_approvals,
                approval_ttl_sec=pol.approval_ttl_sec,
                reasons=[f"explicit_deny_by_policy:{pol.policy_id}:v{pol.version}"],
                evaluated_at=now,
            )

    # Find highest-version active policy explicitly allowing this action type.
    matching = sorted(
        (p for p in active if inp.action_type in p.allowed_action_types),
        key=lambda p: p.version,
        reverse=True,
    )
    if not matching:
        return PolicyEvaluationResult(
            outcome=PolicyDecisionOutcome.DENY,
            risk_level=risk_level,
            requires_human_approval=True,
            matched_policy_id=None,
            matched_policy_version=None,
            required_approvals=1,
            approval_ttl_sec=900,
            reasons=["action_not_allowed_by_any_policy"],
            evaluated_at=now,
        )

    chosen = matching[0]
    denials: list[str] = []
    if inp.environment not in chosen.rules.allowed_environments:
        denials.append(f"environment_not_allowed:{inp.environment}")
    if chosen.rules.allowed_targets and inp.target_service not in chosen.rules.allowed_targets:
        denials.append(f"target_not_allowed:{inp.target_service}")
    if RISK_RANK.get(risk_level, 3) > RISK_RANK.get(chosen.rules.max_risk_level, 1):
        denials.append(f"risk_exceeds_policy_max:{risk_level}>{chosen.rules.max_risk_level}")
    if chosen.rules.require_evidence and not inp.has_valid_evidence:
        denials.append("missing_required_evidence")
    if inp.verification_verdict not in chosen.rules.required_verification_verdicts:
        denials.append(f"verification_verdict_not_permitted:{inp.verification_verdict}")

    if denials:
        return PolicyEvaluationResult(
            outcome=PolicyDecisionOutcome.DENY,
            risk_level=risk_level,
            requires_human_approval=True,
            matched_policy_id=chosen.policy_id,
            matched_policy_version=chosen.version,
            required_approvals=chosen.required_approvals,
            approval_ttl_sec=chosen.approval_ttl_sec,
            reasons=denials,
            evaluated_at=now,
        )

    # Mandatory architecture safety invariant: AI recommendations ALWAYS require human approval.
    return PolicyEvaluationResult(
        outcome=PolicyDecisionOutcome.REQUIRE_APPROVAL,
        risk_level=risk_level,
        requires_human_approval=True,
        matched_policy_id=chosen.policy_id,
        matched_policy_version=chosen.version,
        required_approvals=max(1, chosen.required_approvals),
        approval_ttl_sec=max(60, chosen.approval_ttl_sec),
        reasons=["policy_matched_human_approval_required"],
        evaluated_at=now,
    )


__all__ = [
    "PolicyEvaluationInput",
    "PolicyEvaluationResult",
    "PolicyRules",
    "PolicySnapshot",
    "evaluate_policy",
]
