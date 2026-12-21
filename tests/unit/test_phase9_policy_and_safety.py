"""Unit and negative-security tests for Phase 9 action catalog, risk, policy engine, and handoff."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ev_masre_core.persistence.enums import ApprovalStatus, PolicyDecisionOutcome, RemediationStatus
from ev_masre_core.safety.action_catalog import (
    ACTION_CATALOG,
    compute_canonical_params_hash,
    validate_allowlisted_action,
)
from ev_masre_core.safety.handoff import (
    ExecutionAuthorizationHandoff,
    validate_execution_eligibility,
)
from ev_masre_core.safety.policy_engine import (
    PolicyEvaluationInput,
    PolicyRules,
    PolicySnapshot,
    evaluate_policy,
)
from ev_masre_core.safety.risk import classify_action_risk


def _active_policy(**overrides: object) -> PolicySnapshot:
    defaults: dict[str, object] = {
        "policy_id": uuid4(),
        "version": 1,
        "is_active": True,
        "allowed_action_types": frozenset({"restart_service", "rollback_deployment"}),
        "rules": PolicyRules(),
        "required_approvals": 1,
        "approval_ttl_sec": 900,
    }
    defaults.update(overrides)
    return PolicySnapshot(**defaults)  # type: ignore[arg-type]


def test_action_catalog_allowlist_and_command_rejection() -> None:
    assert set(ACTION_CATALOG.keys()) == {"restart_service", "rollback_deployment"}
    for defn in ACTION_CATALOG.values():
        assert defn.requires_human_approval is True
        assert defn.executor_implemented is False

    defn, params = validate_allowlisted_action(
        action_type="restart_service",
        target_service="checkout-api",
        parameters={"service_name": "checkout-api", "grace_period_seconds": 30},
    )
    assert defn.action_type == "restart_service"
    assert params == {"service_name": "checkout-api", "grace_period_seconds": 30}

    # Unknown action rejected.
    with pytest.raises(ValueError, match="not in the allowlist"):
        validate_allowlisted_action(
            action_type="delete_database", target_service="pg", parameters={}
        )
    # Unsafe target rejected.
    with pytest.raises(ValueError, match="unsafe"):
        validate_allowlisted_action(
            action_type="restart_service",
            target_service="svc; rm -rf /",
            parameters={"service_name": "svc"},
        )
    # Arbitrary shell/SQL commands rejected.
    with pytest.raises(ValueError, match="forbidden command"):
        validate_allowlisted_action(
            action_type="restart_service",
            target_service="checkout-api",
            parameters={"service_name": "bash -c whoami"},
        )
    # Extra unexpected parameters rejected.
    with pytest.raises(ValueError, match="Invalid parameters"):
        validate_allowlisted_action(
            action_type="restart_service",
            target_service="checkout-api",
            parameters={"service_name": "checkout-api", "extra": "nope"},
        )


def test_risk_classification_rules() -> None:
    assert (
        classify_action_risk(
            base_risk_level="low", environment="production", verification_verdict="verified"
        )
        == "medium"
    )
    assert (
        classify_action_risk(
            base_risk_level="medium", environment="staging", verification_verdict="inconclusive"
        )
        == "high"
    )
    assert (
        classify_action_risk(
            base_risk_level="low",
            environment="staging",
            verification_verdict="verified",
            has_valid_evidence=False,
        )
        == "high"
    )
    assert classify_action_risk(base_risk_level="unknown", environment="staging") == "high"


def test_policy_engine_determinism_precedence_and_negative_scenarios() -> None:
    ws_id = uuid4()
    base_inp = PolicyEvaluationInput(
        workspace_id=ws_id,
        action_type="restart_service",
        target_service="checkout-api",
        parameters={"service_name": "checkout-api", "grace_period_seconds": 30},
    )

    # 1. Valid policy still mandates human approval (never auto-executes).
    pol = _active_policy()
    ok = evaluate_policy(base_inp, [pol])
    assert ok.outcome is PolicyDecisionOutcome.REQUIRE_APPROVAL
    assert ok.requires_human_approval is True
    assert ok.matched_policy_id == pol.policy_id

    # 2. No active policy -> deny by default.
    assert evaluate_policy(base_inp, []).outcome is PolicyDecisionOutcome.DENY

    # 3. Explicit deny overrides permissive policy.
    deny_pol = _active_policy(rules=PolicyRules(denied_action_types=["restart_service"]))
    denied = evaluate_policy(base_inp, [pol, deny_pol])
    assert denied.outcome is PolicyDecisionOutcome.DENY
    assert "explicit_deny" in denied.reasons[0]

    # 4. Non-allowlisted action -> deny.
    bad_action = PolicyEvaluationInput(
        workspace_id=ws_id,
        action_type="drop_db",
        target_service="pg",
        parameters={},
    )
    assert evaluate_policy(bad_action, [pol]).outcome is PolicyDecisionOutcome.DENY

    # 5. Missing preconditions -> deny.
    precond = PolicyEvaluationInput(
        workspace_id=ws_id,
        action_type="restart_service",
        target_service="checkout-api",
        parameters={"service_name": "checkout-api"},
        integration_active=False,
        has_action_permission=False,
        target_in_scope=False,
        investigation_status="failed",
    )
    res_pre = evaluate_policy(precond, [pol])
    assert res_pre.outcome is PolicyDecisionOutcome.DENY
    assert "integration_inactive" in res_pre.reasons
    assert "missing_integration_action_permission" in res_pre.reasons
    assert "target_outside_integration_scope" in res_pre.reasons

    # 6. Action not in any active policy -> deny.
    other_pol = _active_policy(allowed_action_types=frozenset({"rollback_deployment"}))
    assert evaluate_policy(base_inp, [other_pol]).outcome is PolicyDecisionOutcome.DENY

    # 7. Environment, target, risk, evidence, and verdict violations -> deny.
    strict_pol = _active_policy(
        rules=PolicyRules(
            allowed_environments=["staging"],
            allowed_targets=["other-svc"],
            max_risk_level="low",
            require_evidence=True,
            required_verification_verdicts=["verified"],
        )
    )
    strict_inp = PolicyEvaluationInput(
        workspace_id=ws_id,
        action_type="restart_service",
        target_service="checkout-api",
        parameters={"service_name": "checkout-api"},
        environment="production",
        has_valid_evidence=False,
        verification_verdict="inconclusive",
    )
    strict_res = evaluate_policy(strict_inp, [strict_pol])
    assert strict_res.outcome is PolicyDecisionOutcome.DENY
    assert any("environment_not_allowed" in r for r in strict_res.reasons)
    assert any("target_not_allowed" in r for r in strict_res.reasons)
    assert any("risk_exceeds_policy_max" in r for r in strict_res.reasons)
    assert "missing_required_evidence" in strict_res.reasons
    assert any("verification_verdict_not_permitted" in r for r in strict_res.reasons)


def test_execution_authorization_handoff_and_stale_protection() -> None:
    now = datetime.now(tz=UTC)
    params = {"service_name": "checkout-api", "grace_period_seconds": 30}
    digest = compute_canonical_params_hash(
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
    )
    handoff = ExecutionAuthorizationHandoff(
        proposal_id=uuid4(),
        approval_request_id=uuid4(),
        approver_id=uuid4(),
        workspace_id=uuid4(),
        incident_id=uuid4(),
        investigation_id=uuid4(),
        integration_id=uuid4(),
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
        params_hash=digest,
        policy_id=uuid4(),
        policy_version=2,
        expires_at=now + timedelta(minutes=15),
        idempotency_key="idem-1",
        correlation_id="corr-1",
    )
    assert handoff.execution_status == "pending_phase_10"

    ok = validate_execution_eligibility(
        handoff=handoff,
        current_approval_status=ApprovalStatus.APPROVED.value,
        current_proposal_status=RemediationStatus.APPROVED.value,
        current_action_type="restart_service",
        current_target_service="checkout-api",
        current_parameters=params,
        current_policy_active=True,
        current_policy_version=2,
        integration_active=True,
        has_action_permission=True,
        incident_open=True,
        now=now,
    )
    assert ok.eligible is True

    # Multiple tampering / stale failures all caught fail-closed.
    bad = validate_execution_eligibility(
        handoff=handoff,
        current_approval_status=ApprovalStatus.REJECTED.value,
        current_proposal_status=RemediationStatus.REJECTED.value,
        current_action_type="restart_service",
        current_target_service="OTHER-SERVICE",
        current_parameters={"service_name": "checkout-api", "grace_period_seconds": 99},
        current_policy_active=False,
        current_policy_version=3,
        integration_active=False,
        has_action_permission=False,
        incident_open=False,
        already_consumed=True,
        now=now + timedelta(hours=1),
    )
    assert bad.eligible is False
    assert "approval_already_consumed" in bad.reasons
    assert "approval_expired" in bad.reasons
    assert "proposal_binding_mismatch" in bad.reasons
    assert "policy_stale_or_inactive" in bad.reasons
    assert "integration_inactive" in bad.reasons
    assert "missing_integration_action_permission" in bad.reasons
    assert "incident_not_open" in bad.reasons
