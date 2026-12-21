"""Unit, recovery, negative-security, and API tests for Phase 10 Remediation & Recovery."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.app import create_app
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.persistence.enums import (
    ApprovalStatus,
    IncidentStatus,
    RecoveryCheckStatus,
    RemediationStatus,
)
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.persistence.models.safety import RecoveryCheck, RemediationAction
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord, OutboxEvent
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
from ev_masre_core.remediation.service import RemediationService
from ev_masre_core.safety.action_catalog import compute_canonical_params_hash
from ev_masre_core.safety.handoff import ExecutionAuthorizationHandoff
from ev_masre_core.shared.errors import ConflictError, ForbiddenError


class _FakeExecutor:
    """Deterministic test-only executor adapter (no real infrastructure calls)."""

    def __init__(
        self,
        *,
        action_type: str = "restart_service",
        provider_type: str = "container_api",
        outcome: ExecutionResult | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.action_type = action_type
        self.provider_type = provider_type
        self.outcome = outcome or ExecutionResult(
            status=ExecutionStatus.ACCEPTED,
            external_operation_id="op-test-1",
            message="accepted by sandbox mock",
        )
        self.exc = exc
        self.calls = 0

    async def execute(self, _ctx: AuthorizedExecutionContext) -> ExecutionResult:
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.outcome

    async def get_operation_status(self, *, external_operation_id: str) -> ExecutionResult:
        return ExecutionResult(
            status=ExecutionStatus.COMPLETED, external_operation_id=external_operation_id
        )


class _ScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> _ScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.exec_results: list[list[Any]] = []

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def execute(self, _stmt: Any) -> _ScalarResult:
        items = self.exec_results.pop(0) if self.exec_results else []
        return _ScalarResult(items)


def _make_action_and_handoff(
    *, status: str = RemediationStatus.APPROVED.value
) -> tuple[RemediationAction, ExecutionAuthorizationHandoff, datetime]:
    now = datetime.now(tz=UTC)
    params = {"service_name": "checkout-api", "grace_period_seconds": 30}
    digest = compute_canonical_params_hash(
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
    )
    ws_id = uuid4()
    inc_id = uuid4()
    action = RemediationAction(
        id=uuid4(),
        workspace_id=ws_id,
        incident_id=inc_id,
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
        params_hash=digest,
        risk_level="medium",
        requires_human_approval=True,
        status=status,
        origin="ai_advisory",
        idempotency_key="idem-rem-1",
    )
    handoff = ExecutionAuthorizationHandoff(
        proposal_id=action.id,
        approval_request_id=uuid4(),
        approver_id=uuid4(),
        workspace_id=ws_id,
        incident_id=inc_id,
        investigation_id=uuid4(),
        integration_id=uuid4(),
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
        params_hash=digest,
        policy_id=uuid4(),
        policy_version=1,
        expires_at=now + timedelta(minutes=15),
        idempotency_key="idem-rem-1",
        correlation_id="corr-rem-1",
    )
    return action, handoff, now


def test_executor_registry_and_allowlist() -> None:
    reg = ExecutorRegistry()
    assert reg.resolve(action_type="restart_service", provider_type="container_api") is None
    ex = _FakeExecutor()
    reg.register(ex)
    assert reg.registered_keys() == (("restart_service", "container_api"),)

    with pytest.raises(ValueError, match="already registered"):
        reg.register(ex)
    with pytest.raises(ValueError, match="non-allowlisted"):
        reg.register(_FakeExecutor(action_type="run_shell"))


def test_recovery_criteria_prevents_false_recovery() -> None:
    now = datetime.now(tz=UTC)
    criteria = RecoveryCriteria(
        max_error_rate=0.05, max_latency_ms=500.0, min_samples=3, required_healthy_ratio=1.0
    )

    # Deadline exceeded -> failed.
    assert (
        evaluate_recovery_criteria(
            criteria=criteria, samples=[], now=now, deadline_exceeded=True
        ).status
        is RecoveryCheckStatus.FAILED
    )

    # Missing/stale telemetry -> inconclusive (never healthy zero!).
    stale = [
        TelemetrySample(
            observed_at=now - timedelta(minutes=10),
            error_rate=0.0,
            latency_ms=10.0,
            service_ready=True,
        )
    ]
    res_stale = evaluate_recovery_criteria(criteria=criteria, samples=stale, now=now)
    assert res_stale.status is RecoveryCheckStatus.INCONCLUSIVE
    assert res_stale.stale_samples_ignored == 1

    # Missing metric values -> inconclusive.
    missing = [TelemetrySample(observed_at=now, error_rate=None, latency_ms=None) for _ in range(3)]
    assert (
        evaluate_recovery_criteria(criteria=criteria, samples=missing, now=now).status
        is RecoveryCheckStatus.INCONCLUSIVE
    )

    # Unhealthy ratio -> failed.
    mixed = [
        TelemetrySample(observed_at=now, error_rate=0.01, latency_ms=100.0, service_ready=True),
        TelemetrySample(observed_at=now, error_rate=0.01, latency_ms=100.0, service_ready=True),
        TelemetrySample(observed_at=now, error_rate=0.25, latency_ms=900.0, service_ready=True),
    ]
    assert (
        evaluate_recovery_criteria(criteria=criteria, samples=mixed, now=now).status
        is RecoveryCheckStatus.FAILED
    )

    # Sustained healthy fresh samples -> passed.
    healthy = [
        TelemetrySample(observed_at=now, error_rate=0.01, latency_ms=120.0, service_ready=True)
        for _ in range(3)
    ]
    assert (
        evaluate_recovery_criteria(criteria=criteria, samples=healthy, now=now).status
        is RecoveryCheckStatus.PASSED
    )


async def test_remediation_service_safety_gate_execution_and_recovery() -> None:
    session = _FakeSession()
    action, handoff, now = _make_action_and_handoff()
    reg = ExecutorRegistry()
    svc = RemediationService(executor_registry=reg, environment="test")

    # 1. Request execution on unapproved action fails.
    unapproved, _, _ = _make_action_and_handoff(status=RemediationStatus.PROPOSED.value)
    session.exec_results = [[unapproved]]
    with pytest.raises(ConflictError):
        await svc.request_execution(
            session,  # type: ignore[arg-type]
            workspace_id=unapproved.workspace_id,
            remediation_id=unapproved.id,
            actor_id=uuid4(),
            correlation_id="c-1",
        )

    # 2. Request execution on approved action creates durable max_attempts=1 job + outbox.
    session.exec_results = [[action]]
    job = await svc.request_execution(
        session,  # type: ignore[arg-type]
        workspace_id=action.workspace_id,
        remediation_id=action.id,
        actor_id=uuid4(),
        correlation_id="c-2",
    )
    assert job.max_attempts == 1
    assert any(isinstance(o, OutboxEvent) for o in session.added)

    # 3. Missing executor fails safely.
    with pytest.raises(ConflictError, match="No approved executor"):
        await svc.execute_authorized_action(
            session,  # type: ignore[arg-type]
            action=action,
            handoff=handoff,
            current_approval_status=ApprovalStatus.APPROVED.value,
            current_policy_active=True,
            current_policy_version=1,
            integration_active=True,
            has_action_permission=True,
            incident_open=True,
            now=now,
        )

    # 4. Revoked permission denied before touching executor.
    ex = _FakeExecutor()
    reg.register(ex)
    with pytest.raises(ForbiddenError):
        await svc.execute_authorized_action(
            session,  # type: ignore[arg-type]
            action=action,
            handoff=handoff,
            current_approval_status=ApprovalStatus.APPROVED.value,
            current_policy_active=True,
            current_policy_version=1,
            integration_active=True,
            has_action_permission=False,
            incident_open=True,
            now=now,
        )
    assert ex.calls == 0

    # 5. Accepted execution moves to VERIFYING_RECOVERY — NOT resolved!
    res = await svc.execute_authorized_action(
        session,  # type: ignore[arg-type]
        action=action,
        handoff=handoff,
        current_approval_status=ApprovalStatus.APPROVED.value,
        current_policy_active=True,
        current_policy_version=1,
        integration_active=True,
        has_action_permission=True,
        incident_open=True,
        now=now,
    )
    assert res.status is ExecutionStatus.ACCEPTED
    assert action.status == RemediationStatus.VERIFYING_RECOVERY.value
    assert ex.calls == 1

    # 6. Cancellation while verifying cannot claim external reversal.
    session.exec_results = [[action]]
    _a, cancelled = await svc.cancel_remediation(
        session,  # type: ignore[arg-type]
        workspace_id=action.workspace_id,
        remediation_id=action.id,
        actor_id=uuid4(),
        correlation_id="c-cancel",
    )
    assert cancelled is False

    # 7. Recovery failure escalates incident to NEEDS_ATTENTION.
    inc = Incident(
        id=action.incident_id,
        workspace_id=action.workspace_id,
        project_id=uuid4(),
        service_names=["checkout-api"],
        severity="high",
        status=IncidentStatus.REMEDIATING.value,
        title="Spike",
        symptom_summary="High latency",
        correlation_id="c",
        detected_at=now,
    )
    ev_fail = await svc.record_recovery_check(
        session,  # type: ignore[arg-type]
        action=action,
        incident=inc,
        criteria=RecoveryCriteria(min_samples=2),
        samples=[],
        now=now,
    )
    assert ev_fail.status is RecoveryCheckStatus.INCONCLUSIVE
    assert inc.status == IncidentStatus.NEEDS_ATTENTION.value
    assert action.status == RemediationStatus.RECOVERY_FAILED.value

    # 8. Sustained healthy recovery resolves incident.
    ev_ok = await svc.record_recovery_check(
        session,  # type: ignore[arg-type]
        action=action,
        incident=inc,
        criteria=RecoveryCriteria(min_samples=2),
        samples=[
            TelemetrySample(observed_at=now, error_rate=0.01, latency_ms=100.0, service_ready=True),
            TelemetrySample(observed_at=now, error_rate=0.01, latency_ms=100.0, service_ready=True),
        ],
        now=now,
    )
    assert ev_ok.status is RecoveryCheckStatus.PASSED
    assert inc.status == IncidentStatus.RESOLVED.value
    assert action.status == RemediationStatus.SUCCEEDED.value
    assert any(isinstance(o, AuditEvent) for o in session.added)

    # 9. Timeout after dispatch produces UNCERTAIN (never auto-retried).
    act_to, ho_to, _ = _make_action_and_handoff()
    reg_to = ExecutorRegistry()
    reg_to.register(_FakeExecutor(exc=TimeoutError("lost response")))
    svc_to = RemediationService(executor_registry=reg_to, environment="test")
    res_to = await svc_to.execute_authorized_action(
        session,  # type: ignore[arg-type]
        action=act_to,
        handoff=ho_to,
        current_approval_status=ApprovalStatus.APPROVED.value,
        current_policy_active=True,
        current_policy_version=1,
        integration_active=True,
        has_action_permission=True,
        incident_open=True,
        now=now,
    )
    assert res_to.status is ExecutionStatus.UNCERTAIN
    assert act_to.status == RemediationStatus.EXECUTION_FAILED.value


def test_remediation_rest_apis(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(environment=Environment.TEST)
    pg_mgr = MagicMock()
    pg_mgr.initialize = MagicMock()
    pg_mgr.dispose = AsyncMock()
    redis_mgr = MagicMock()
    redis_mgr.initialize = MagicMock()
    redis_mgr.close = AsyncMock()
    app = create_app(
        settings=settings,
        postgres_manager=pg_mgr,
        redis_manager=redis_mgr,
        configure_app_logging=False,
    )
    action, _, now = _make_action_and_handoff()
    session = _FakeSession()
    fake_user = SimpleNamespace(id=uuid4())

    async def _override_user() -> Any:
        return fake_user

    async def _override_session() -> Any:
        yield session

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_db_session] = _override_session
    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.identity.WorkspaceMemberRepository.get_active_membership",
        AsyncMock(return_value=(SimpleNamespace(status="active"), SimpleNamespace(name="admin"))),
    )
    job = JobRecord(
        id=uuid4(),
        workspace_id=action.workspace_id,
        job_type="remediation.execute",
        correlation_id="c",
    )
    check = RecoveryCheck(
        id=uuid4(),
        workspace_id=action.workspace_id,
        incident_id=action.incident_id,
        remediation_action_id=action.id,
        check_type="telemetry_health",
        status="passed",
        criteria={},
        observed_metrics={},
        checked_at=now,
    )
    monkeypatch.setattr(RemediationService, "list_remediations", AsyncMock(return_value=[action]))
    monkeypatch.setattr(RemediationService, "get_remediation", AsyncMock(return_value=action))
    monkeypatch.setattr(RemediationService, "request_execution", AsyncMock(return_value=job))
    monkeypatch.setattr(
        RemediationService, "cancel_remediation", AsyncMock(return_value=(action, True))
    )
    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.safety.RemediationRepository.list_recovery_checks",
        AsyncMock(return_value=SimpleNamespace(items=[check])),
    )

    ws = action.workspace_id
    rid = action.id
    with TestClient(app) as client:
        assert client.get(f"/api/v1/remediations?workspace_id={ws}").status_code == 200
        assert client.get(f"/api/v1/remediations/{rid}?workspace_id={ws}").status_code == 200
        assert client.get(f"/api/v1/remediations/{rid}/status?workspace_id={ws}").status_code == 200
        assert (
            client.get(f"/api/v1/remediations/{rid}/recovery?workspace_id={ws}").status_code == 200
        )
        assert (
            client.post(f"/api/v1/remediations/{rid}/execute?workspace_id={ws}").status_code == 202
        )
        c_res = client.post(f"/api/v1/remediations/{rid}/cancel?workspace_id={ws}")
        assert c_res.status_code == 200
        assert c_res.json()["external_reversal_claimed"] is False
