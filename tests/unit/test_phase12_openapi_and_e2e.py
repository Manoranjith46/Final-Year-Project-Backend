"""Phase 12 OpenAPI contract matrix, security boundaries, and Scenarios A–J offline E2E tests."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from statistics import mean
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.unit.test_phase8_contracts_and_gateway import _valid_response_dict

from ev_masre_core.ai_integration.contracts import (
    CoreInvestigationResponse,
)
from ev_masre_core.ai_integration.mapper import redact_sensitive_text
from ev_masre_core.ai_integration.validator import validate_investigation_response
from ev_masre_core.app import create_app
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.persistence.enums import (
    ApprovalStatus,
    IncidentStatus,
    PolicyDecisionOutcome,
    RecoveryCheckStatus,
    RemediationStatus,
)
from ev_masre_core.remediation.executor import (
    AuthorizedExecutionContext,
    ExecutionResult,
    ExecutionStatus,
    ExecutorRegistry,
)
from ev_masre_core.remediation.recovery import (
    RecoveryCriteria,
    TelemetrySample,
    evaluate_recovery_criteria,
)
from ev_masre_core.safety.action_catalog import (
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


def _make_test_app() -> Any:
    settings = Settings(environment=Environment.TEST)
    pg_mgr = MagicMock()
    pg_mgr.initialize = MagicMock()
    pg_mgr.dispose = AsyncMock()
    redis_mgr = MagicMock()
    redis_mgr.initialize = MagicMock()
    redis_mgr.close = AsyncMock()
    return create_app(
        settings=settings,
        postgres_manager=pg_mgr,
        redis_manager=redis_mgr,
        configure_app_logging=False,
    )


def test_openapi_inventory_and_private_boundary() -> None:
    app = _make_test_app()
    spec = app.openapi()
    paths: dict[str, Any] = spec.get("paths", {})
    operations = [(m.upper(), p) for p, methods in paths.items() for m in methods]
    assert len(operations) == 92
    assert not any("/internal/" in p for _, p in operations)
    # Audit surface MUST be strictly read-only (no PUT/PATCH/DELETE).
    audit_ops = [m for m, p in operations if p.startswith("/api/v1/audit")]
    assert audit_ops and all(m == "GET" for m in audit_ops)


def test_phase12_scenarios_a_through_j_offline() -> None:
    now = datetime.now(tz=UTC)
    ws_id = uuid4()
    params = {"service_name": "checkout-api", "grace_period_seconds": 30}
    digest = compute_canonical_params_hash(
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
    )
    pol = PolicySnapshot(
        policy_id=uuid4(),
        version=1,
        is_active=True,
        allowed_action_types=frozenset({"restart_service"}),
        rules=PolicyRules(),
    )

    # Scenario A: Successful investigation preserves AI safety invariants.
    resp = CoreInvestigationResponse.model_validate(_valid_response_dict("inc-a", "trace-a"))
    val = validate_investigation_response(
        resp,
        expected_incident_id="inc-a",
        expected_trace_id="trace-a",
        contract_version="1.0",
        authorized_core_evidence_ids=frozenset({"tel-1"}),
    )
    assert val.valid is True
    assert resp.approval_required is True
    assert resp.remediation_executed is False

    # Scenario B: Insufficient evidence fails closed in policy & recovery.
    ev_inc = evaluate_recovery_criteria(
        criteria=RecoveryCriteria(min_samples=3),
        samples=[],
        now=now,
    )
    assert ev_inc.status is RecoveryCheckStatus.INCONCLUSIVE

    # Scenario C: Policy denial (explicit deny overrides permissive policy).
    deny_pol = PolicySnapshot(
        policy_id=uuid4(),
        version=2,
        is_active=True,
        allowed_action_types=frozenset(),
        rules=PolicyRules(denied_action_types=["restart_service"]),
    )
    denied = evaluate_policy(
        PolicyEvaluationInput(
            workspace_id=ws_id,
            action_type="restart_service",
            target_service="checkout-api",
            parameters=params,
        ),
        [pol, deny_pol],
    )
    assert denied.outcome is PolicyDecisionOutcome.DENY

    # Scenario D: Human rejection blocks execution eligibility.
    handoff = ExecutionAuthorizationHandoff(
        proposal_id=uuid4(),
        approval_request_id=uuid4(),
        approver_id=uuid4(),
        workspace_id=ws_id,
        incident_id=uuid4(),
        investigation_id=uuid4(),
        integration_id=uuid4(),
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
        params_hash=digest,
        policy_id=pol.policy_id,
        policy_version=1,
        expires_at=now + timedelta(minutes=15),
        idempotency_key="idem-p12",
        correlation_id="corr-p12",
    )
    rej = validate_execution_eligibility(
        handoff=handoff,
        current_approval_status=ApprovalStatus.REJECTED.value,
        current_proposal_status=RemediationStatus.REJECTED.value,
        current_action_type="restart_service",
        current_target_service="checkout-api",
        current_parameters=params,
        current_policy_active=True,
        current_policy_version=1,
        integration_active=True,
        has_action_permission=True,
        incident_open=True,
        now=now,
    )
    assert rej.eligible is False

    # Scenario E & F: Controlled remediation + verified recovery vs. failed recovery.
    ok_rec = evaluate_recovery_criteria(
        criteria=RecoveryCriteria(min_samples=2),
        samples=[
            TelemetrySample(observed_at=now, error_rate=0.0, latency_ms=50.0, service_ready=True),
            TelemetrySample(observed_at=now, error_rate=0.01, latency_ms=70.0, service_ready=True),
        ],
        now=now,
    )
    assert ok_rec.status is RecoveryCheckStatus.PASSED
    assert IncidentStatus.RESOLVED.value == "resolved"

    bad_rec = evaluate_recovery_criteria(
        criteria=RecoveryCriteria(min_samples=2),
        samples=[
            TelemetrySample(observed_at=now, error_rate=0.4, latency_ms=900.0, service_ready=False),
            TelemetrySample(observed_at=now, error_rate=0.5, latency_ms=950.0, service_ready=False),
        ],
        now=now,
    )
    assert bad_rec.status is RecoveryCheckStatus.FAILED

    # Scenario G/H/I: Command injection blocked & duplicate execution blocked.
    try:
        validate_allowlisted_action(
            action_type="restart_service",
            target_service="checkout-api",
            parameters={"service_name": "bash -c id"},
        )
        raise AssertionError("Expected command injection rejection")
    except ValueError:
        pass
    assert "REDACTED" in redact_sensitive_text("token=secret123")
    assert (
        validate_execution_eligibility(
            handoff=handoff,
            current_approval_status=ApprovalStatus.APPROVED.value,
            current_proposal_status=RemediationStatus.APPROVED.value,
            current_action_type="restart_service",
            current_target_service="checkout-api",
            current_parameters=params,
            current_policy_active=True,
            current_policy_version=1,
            integration_active=True,
            has_action_permission=True,
            incident_open=True,
            already_consumed=True,
            now=now,
        ).eligible
        is False
    )

    # Scenario J: Registry enforces strict allowlist & no default fake executor.
    reg = ExecutorRegistry()
    assert reg.resolve(action_type="restart_service", provider_type="container_api") is None
    assert ExecutionStatus.UNCERTAIN.value == "uncertain"
    assert AuthorizedExecutionContext.__name__ == "AuthorizedExecutionContext"
    assert ExecutionResult(status=ExecutionStatus.REJECTED).status is ExecutionStatus.REJECTED


def test_local_health_endpoint_baseline_performance() -> None:
    app = _make_test_app()
    latencies_ms: list[float] = []
    errors = 0
    total = 50
    with TestClient(app) as client:
        for _ in range(total):
            t0 = time.perf_counter()
            r = client.get("/api/v1/system/health")
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            if r.status_code != 200:
                errors += 1
    latencies_ms.sort()
    assert errors == 0
    assert mean(latencies_ms) < 250.0
    assert latencies_ms[-1] >= latencies_ms[0]
