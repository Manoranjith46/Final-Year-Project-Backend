"""Unit tests for Phase 9 PolicyService, ApprovalService, and Policy/Approval REST APIs."""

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
    ApprovalDecisionValue,
    ApprovalStatus,
    PolicyDecisionOutcome,
    RemediationStatus,
)
from ev_masre_core.persistence.models.safety import ApprovalRequest, Policy, RemediationAction
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.safety.action_catalog import compute_canonical_params_hash
from ev_masre_core.safety.policy_engine import (
    PolicyEvaluationInput,
    PolicyEvaluationResult,
    PolicyRules,
)
from ev_masre_core.safety.service import ApprovalService, PolicyService
from ev_masre_core.shared.errors import ConflictError, ForbiddenError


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
        self.objects: dict[tuple[type[Any], Any], Any] = {}
        self.exec_results: list[list[Any]] = []

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()
        self.added.append(obj)
        self.objects[(type(obj), obj.id)] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def get(self, model: type[Any], pk: Any) -> Any:
        return self.objects.get((model, pk))

    async def execute(self, _stmt: Any) -> _ScalarResult:
        items = self.exec_results.pop(0) if self.exec_results else []
        return _ScalarResult(items)


async def test_policy_and_approval_services_full_lifecycle() -> None:
    session = _FakeSession()
    pol_svc = PolicyService()
    app_svc = ApprovalService()
    ws_id = uuid4()
    actor_id = uuid4()

    # Cannot create policy disabling mandatory human approval.
    with pytest.raises(ConflictError):
        await pol_svc.create_policy(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            actor_id=actor_id,
            name="unsafe",
            allowed_action_types=["restart_service"],
            rules=PolicyRules(require_human_approval=False),
        )

    pol = await pol_svc.create_policy(
        session,  # type: ignore[arg-type]
        workspace_id=ws_id,
        actor_id=actor_id,
        name="prod-safe",
        allowed_action_types=["restart_service"],
        rules=PolicyRules(),
    )
    assert pol.version == 1
    assert pol.is_active is True

    # Versioning archives previous version and creates version 2.
    session.exec_results = [[pol]]
    pol_v2 = await pol_svc.create_new_version(
        session,  # type: ignore[arg-type]
        workspace_id=ws_id,
        policy_id=pol.id,
        actor_id=actor_id,
    )
    assert pol.is_active is False
    assert pol_v2.version == 2

    # Archive preserves record.
    session.exec_results = [[pol_v2]]
    archived = await pol_svc.archive_policy(
        session,  # type: ignore[arg-type]
        workspace_id=ws_id,
        policy_id=pol_v2.id,
        actor_id=actor_id,
    )
    assert archived.is_active is False

    # Evaluate against active policy and persist decision.
    pol_v2.is_active = True
    params = {"service_name": "checkout-api", "grace_period_seconds": 30}
    params_hash = compute_canonical_params_hash(
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
    )
    proposal = RemediationAction(
        id=uuid4(),
        workspace_id=ws_id,
        incident_id=uuid4(),
        action_type="restart_service",
        target_service="checkout-api",
        parameters=params,
        params_hash=params_hash,
        risk_level="medium",
        requires_human_approval=True,
        status=RemediationStatus.PROPOSED.value,
        origin="ai_advisory",
        idempotency_key="idem-p1",
    )
    session.objects[(RemediationAction, proposal.id)] = proposal
    session.exec_results = [[pol_v2]]

    eval_res = await pol_svc.evaluate_for_workspace(
        session,  # type: ignore[arg-type]
        inp=PolicyEvaluationInput(
            workspace_id=ws_id,
            action_type="restart_service",
            target_service="checkout-api",
            parameters=params,
        ),
        remediation_action_id=proposal.id,
    )
    assert eval_res.outcome is PolicyDecisionOutcome.REQUIRE_APPROVAL

    # Denied evaluation cannot create approval request.
    denied_eval = PolicyEvaluationResult(
        outcome=PolicyDecisionOutcome.DENY,
        risk_level="high",
        requires_human_approval=True,
        matched_policy_id=None,
        matched_policy_version=None,
        required_approvals=1,
        approval_ttl_sec=900,
    )
    with pytest.raises(ConflictError):
        await app_svc.create_approval_request(
            session,  # type: ignore[arg-type]
            proposal=proposal,
            evaluation=denied_eval,
        )

    # Create valid pending approval request.
    req = await app_svc.create_approval_request(
        session,  # type: ignore[arg-type]
        proposal=proposal,
        evaluation=eval_res,
    )
    assert req.status == ApprovalStatus.PENDING.value
    assert proposal.status == RemediationStatus.AWAITING_APPROVAL.value

    # Non-human approver (AI agent / worker) rejected.
    with pytest.raises(ForbiddenError):
        await app_svc.decide(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            approval_id=req.id,
            approver_id=actor_id,
            approver_type="ai_agent",
            decision=ApprovalDecisionValue.APPROVE,
        )

    # Authorized human approval succeeds (still unexecuted!).
    session.exec_results = [[req]]
    decided = await app_svc.decide(
        session,  # type: ignore[arg-type]
        workspace_id=ws_id,
        approval_id=req.id,
        approver_id=actor_id,
        approver_type="user",
        decision=ApprovalDecisionValue.APPROVE,
        comment="verified runbook",
    )
    assert decided.status == ApprovalStatus.APPROVED.value
    assert proposal.status == RemediationStatus.APPROVED.value
    assert any(isinstance(o, AuditEvent) and o.action == "approval.approved" for o in session.added)

    # Conflicting / duplicate terminal decision rejected.
    session.exec_results = [[req]]
    with pytest.raises(ConflictError):
        await app_svc.decide(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            approval_id=req.id,
            approver_id=actor_id,
            approver_type="user",
            decision=ApprovalDecisionValue.REJECT,
        )

    # Expired approval rejected and transitioned to expired.
    exp_req = ApprovalRequest(
        id=uuid4(),
        workspace_id=ws_id,
        incident_id=proposal.incident_id,
        remediation_action_id=proposal.id,
        status=ApprovalStatus.PENDING.value,
        action_params_hash=params_hash,
        required_approvals=1,
        expires_at=datetime.now(tz=UTC) - timedelta(seconds=10),
    )
    session.exec_results = [[exp_req]]
    with pytest.raises(ConflictError, match="expired"):
        await app_svc.decide(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            approval_id=exp_req.id,
            approver_id=actor_id,
            approver_type="user",
            decision=ApprovalDecisionValue.APPROVE,
        )
    assert exp_req.status == ApprovalStatus.EXPIRED.value

    # Modified proposal invalidates approval request.
    tampered_req = ApprovalRequest(
        id=uuid4(),
        workspace_id=ws_id,
        incident_id=proposal.incident_id,
        remediation_action_id=proposal.id,
        status=ApprovalStatus.PENDING.value,
        action_params_hash="0" * 64,
        required_approvals=1,
        expires_at=datetime.now(tz=UTC) + timedelta(minutes=10),
    )
    session.exec_results = [[tampered_req]]
    with pytest.raises(ConflictError, match="binding"):
        await app_svc.decide(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            approval_id=tampered_req.id,
            approver_id=actor_id,
            approver_type="user",
            decision=ApprovalDecisionValue.APPROVE,
        )
    assert tampered_req.status == ApprovalStatus.CANCELLED.value


def test_policy_and_approval_rest_apis(monkeypatch: pytest.MonkeyPatch) -> None:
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

    ws_id = uuid4()
    pol_id = uuid4()
    app_id = uuid4()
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

    pol = Policy(
        id=pol_id,
        workspace_id=ws_id,
        name="prod-policy",
        version=1,
        is_active=True,
        allowed_action_types=["restart_service"],
        rules=PolicyRules().model_dump(mode="json"),
        required_approvals=1,
        approval_ttl_sec=900,
    )
    req = ApprovalRequest(
        id=app_id,
        workspace_id=ws_id,
        incident_id=uuid4(),
        remediation_action_id=uuid4(),
        status=ApprovalStatus.PENDING.value,
        action_params_hash="a" * 64,
        required_approvals=1,
        expires_at=datetime.now(tz=UTC) + timedelta(minutes=15),
    )
    eval_res = PolicyEvaluationResult(
        outcome=PolicyDecisionOutcome.REQUIRE_APPROVAL,
        risk_level="medium",
        requires_human_approval=True,
        matched_policy_id=pol_id,
        matched_policy_version=1,
        required_approvals=1,
        approval_ttl_sec=900,
        reasons=["policy_matched_human_approval_required"],
    )

    monkeypatch.setattr(PolicyService, "create_policy", AsyncMock(return_value=pol))
    monkeypatch.setattr(PolicyService, "list_policies", AsyncMock(return_value=[pol]))
    monkeypatch.setattr(PolicyService, "get_policy", AsyncMock(return_value=pol))
    monkeypatch.setattr(PolicyService, "create_new_version", AsyncMock(return_value=pol))
    monkeypatch.setattr(PolicyService, "archive_policy", AsyncMock(return_value=pol))
    monkeypatch.setattr(PolicyService, "evaluate_for_workspace", AsyncMock(return_value=eval_res))
    monkeypatch.setattr(ApprovalService, "list_requests", AsyncMock(return_value=[req]))
    monkeypatch.setattr(ApprovalService, "get_request", AsyncMock(return_value=req))
    monkeypatch.setattr(ApprovalService, "decide", AsyncMock(return_value=req))

    with TestClient(app) as client:
        # Policy APIs (static /evaluate MUST NOT be swallowed by /{policy_id}).
        assert (
            client.post(
                f"/api/v1/policies?workspace_id={ws_id}",
                json={"name": "prod-policy", "allowed_action_types": ["restart_service"]},
            ).status_code
            == 201
        )
        assert client.get(f"/api/v1/policies?workspace_id={ws_id}").status_code == 200
        ev = client.post(
            f"/api/v1/policies/evaluate?workspace_id={ws_id}",
            json={
                "action_type": "restart_service",
                "target_service": "checkout-api",
                "parameters": {"service_name": "checkout-api"},
            },
        )
        assert ev.status_code == 200
        assert ev.json()["decision"] == "require_approval"
        assert ev.json()["requires_human_approval"] is True
        assert client.get(f"/api/v1/policies/{pol_id}?workspace_id={ws_id}").status_code == 200
        assert (
            client.patch(f"/api/v1/policies/{pol_id}?workspace_id={ws_id}", json={}).status_code
            == 200
        )
        assert client.delete(f"/api/v1/policies/{pol_id}?workspace_id={ws_id}").status_code == 200

        # Approval APIs.
        assert client.get(f"/api/v1/approvals?workspace_id={ws_id}").status_code == 200
        assert client.get(f"/api/v1/approvals/{app_id}?workspace_id={ws_id}").status_code == 200
        st = client.get(f"/api/v1/approvals/{app_id}/status?workspace_id={ws_id}")
        assert st.status_code == 200
        assert st.json()["remediation_executed"] is False
        assert (
            client.post(
                f"/api/v1/approvals/{app_id}/approve?workspace_id={ws_id}", json={"comment": "ok"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/approvals/{app_id}/reject?workspace_id={ws_id}", json={"comment": "no"}
            ).status_code
            == 200
        )
