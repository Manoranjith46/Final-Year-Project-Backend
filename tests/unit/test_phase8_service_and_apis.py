"""Unit tests for Phase 8 InvestigationService, worker handler, and Investigation/Agent APIs."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from tests.unit.test_phase8_contracts_and_gateway import _valid_response_dict

from ev_masre_core.ai_integration.contracts import CoreInvestigationResponse
from ev_masre_core.ai_integration.gateway import AIGatewayError, AIGatewayResult
from ev_masre_core.ai_integration.service import (
    InvestigationService,
    get_canonical_agent,
    list_canonical_agents,
)
from ev_masre_core.ai_integration.worker_handler import create_ai_investigation_handler
from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.app import create_app
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.persistence.enums import InvestigationStatus
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.persistence.models.investigations import (
    AgentExecutionRun,
    Diagnosis,
    Investigation,
    VerificationResult,
)
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord, OutboxEvent
from ev_masre_core.shared.errors import ConflictError, DependencyUnavailableError, NotFoundError
from ev_masre_core.workflows.contracts import FailureCategory, JobMessageEnvelope
from ev_masre_core.workflows.handlers import JobContext, JobExecutionError


class _ScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> _ScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None


class _MockSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.objects: dict[tuple[type[Any], Any], Any] = {}
        self.exec_results: list[list[Any]] = []
        self.committed = False

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()
        self.added.append(obj)
        self.objects[(type(obj), obj.id)] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        return None

    async def get(self, model: type[Any], pk: Any) -> Any:
        return self.objects.get((model, pk))

    async def execute(self, _stmt: Any) -> _ScalarResult:
        items = self.exec_results.pop(0) if self.exec_results else []
        return _ScalarResult(items)


async def test_investigation_service_start_retry_and_persist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _MockSession()
    svc = InvestigationService(environment="test")
    ws_id = uuid4()
    proj_id = uuid4()
    actor_id = uuid4()
    inc = Incident(
        id=uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        service_names=["checkout-api"],
        severity="high",
        status="open",
        title="Spike",
        symptom_summary="High 5xx rate",
        correlation_id="c-1",
        detected_at=datetime.now(tz=UTC),
    )

    session.exec_results = [[inc], []]

    inv, job = await svc.start_investigation(
        session,  # type: ignore[arg-type]
        workspace_id=ws_id,
        incident_id=inc.id,
        actor_id=actor_id,
        correlation_id="corr-start",
    )
    assert inv.status == InvestigationStatus.QUEUED.value
    assert inv.approval_required is True
    assert inv.remediation_executed is False
    assert job.id is not None
    assert any(isinstance(o, OutboxEvent) for o in session.added)
    assert any(isinstance(o, AuditEvent) for o in session.added)

    # Active duplicate rejected.
    session.exec_results = [[inc], [inv]]
    with pytest.raises(ConflictError):
        await svc.start_investigation(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            incident_id=inc.id,
            actor_id=actor_id,
            correlation_id="corr-dup",
        )

    # Persist validated result.
    resp = CoreInvestigationResponse.model_validate(_valid_response_dict(str(inc.id), inv.trace_id))
    measurements = await svc.persist_investigation_result(
        session,  # type: ignore[arg-type]
        investigation=inv,
        incident=inc,
        response=resp,
        transport_duration_ms=42.5,
        correlation_id="corr-done",
    )
    assert measurements.agent_execution_count == 5
    assert measurements.total_tokens == 1550
    assert measurements.measurement_source == "fixture"
    assert inv.approval_required is True
    assert inv.remediation_executed is False

    # Retry only allowed for failed/partial/inconclusive/cancelled.
    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.investigations.InvestigationRepository.get_by_id",
        AsyncMock(return_value=inv),
    )
    with pytest.raises(ConflictError):
        await svc.retry_investigation(
            session,  # type: ignore[arg-type]
            workspace_id=ws_id,
            investigation_id=inv.id,
            actor_id=actor_id,
            correlation_id="corr-retry",
        )
    inv.status = InvestigationStatus.FAILED.value
    session.exec_results = [[inc], []]
    inv2, _job2 = await svc.retry_investigation(
        session,  # type: ignore[arg-type]
        workspace_id=ws_id,
        investigation_id=inv.id,
        actor_id=actor_id,
        correlation_id="corr-retry-ok",
    )
    assert inv2.id != inv.id

    assert len(list_canonical_agents()) == 5
    assert get_canonical_agent("diagnosis") is not None
    assert get_canonical_agent("nonexistent") is None


async def test_ai_investigation_worker_handler_outcomes() -> None:
    svc = InvestigationService(environment="test")
    ws_id = uuid4()
    inc = Incident(
        id=uuid4(),
        workspace_id=ws_id,
        project_id=uuid4(),
        service_names=["checkout-api"],
        severity="high",
        status="open",
        title="Spike",
        symptom_summary="High latency",
        correlation_id="c-1",
        detected_at=datetime.now(tz=UTC),
    )
    inv = Investigation(
        id=uuid4(),
        workspace_id=ws_id,
        project_id=inc.project_id,
        incident_id=inc.id,
        trace_id="trace-w1",
        status=InvestigationStatus.QUEUED.value,
        approval_required=True,
        remediation_executed=False,
    )
    session = _MockSession()
    session.objects[(Incident, inc.id)] = inc
    session.objects[(Investigation, inv.id)] = inv

    resp = CoreInvestigationResponse.model_validate(_valid_response_dict(str(inc.id), inv.trace_id))
    gw = MagicMock()
    gw.investigate = AsyncMock(
        return_value=AIGatewayResult(
            response=resp, transport_duration_ms=33.0, contract_version="1.0"
        )
    )

    handler = create_ai_investigation_handler(gateway=gw, service=svc)
    env = JobMessageEnvelope(
        job_id=uuid4(),
        job_type="ai.investigation",
        aggregate_id=inv.id,
        correlation_id="corr-w1",
    )
    ctx = JobContext(
        job_id=env.job_id, worker_id="w1", correlation_id="corr-w1", envelope=env, attempt=1
    )

    outcome = await handler(session, ctx)  # type: ignore[arg-type]
    assert outcome.status == "succeeded"
    assert inv.status == InvestigationStatus.COMPLETED.value

    # Duplicate delivery on completed investigation short-circuits safely.
    dup = await handler(session, ctx)  # type: ignore[arg-type]
    assert dup.reason == "already_completed"

    # Ambiguous timeout raises CONNECTION_TIMEOUT JobExecutionError.
    inv.status = InvestigationStatus.QUEUED.value
    gw.investigate = AsyncMock(
        side_effect=AIGatewayError("timeout", code="ai_service_timeout", ambiguous=True)
    )
    with pytest.raises(JobExecutionError) as err_to:
        await handler(session, ctx)  # type: ignore[arg-type]
    assert err_to.value.category is FailureCategory.CONNECTION_TIMEOUT

    # Dependency unavailable maps to PROVIDER_UNAVAILABLE.
    inv.status = InvestigationStatus.QUEUED.value
    gw.investigate = AsyncMock(side_effect=DependencyUnavailableError("down"))
    with pytest.raises(JobExecutionError) as err_unavail:
        await handler(session, ctx)  # type: ignore[arg-type]
    assert err_unavail.value.category is FailureCategory.PROVIDER_UNAVAILABLE

    # Missing aggregate_id fails cleanly.
    bad_env = JobMessageEnvelope(job_id=uuid4(), job_type="ai.investigation", correlation_id="c")
    bad_ctx = JobContext(
        job_id=bad_env.job_id, worker_id="w1", correlation_id="c", envelope=bad_env, attempt=1
    )
    with pytest.raises(JobExecutionError):
        await handler(session, bad_ctx)  # type: ignore[arg-type]


def test_investigation_and_agent_apis_and_route_priority(monkeypatch: pytest.MonkeyPatch) -> None:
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
    inc_id = uuid4()
    inv_id = uuid4()
    run_id = uuid4()
    fake_user = SimpleNamespace(id=uuid4())
    session = _MockSession()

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

    inv = Investigation(
        id=inv_id,
        workspace_id=ws_id,
        project_id=uuid4(),
        incident_id=inc_id,
        trace_id="trace-api-1",
        status="completed",
        summary="done",
        approval_required=True,
        remediation_executed=False,
        warnings=[],
        errors=[],
    )
    job = JobRecord(id=uuid4(), workspace_id=ws_id, job_type="ai.investigation", correlation_id="c")
    diag = Diagnosis(
        id=uuid4(),
        workspace_id=ws_id,
        investigation_id=inv_id,
        incident_id=inc_id,
        rank=1,
        title="H1",
        root_cause_summary="root",
        confidence_score=Decimal("0.850"),
        confidence_level="high",
        distinction_notes=[],
    )
    ver = VerificationResult(
        id=uuid4(),
        workspace_id=ws_id,
        investigation_id=inv_id,
        verdict="verified",
        safety_compliant=True,
        calibrated_confidence=Decimal("0.850"),
        checks_passed=[],
        issues_found=[],
    )
    run = AgentExecutionRun(
        id=run_id,
        workspace_id=ws_id,
        investigation_id=inv_id,
        agent_name="diagnosis",
        status="success",
        warnings=[],
    )

    monkeypatch.setattr(
        InvestigationService, "start_investigation", AsyncMock(return_value=(inv, job))
    )
    monkeypatch.setattr(InvestigationService, "get_investigation", AsyncMock(return_value=inv))
    monkeypatch.setattr(
        InvestigationService, "retry_investigation", AsyncMock(return_value=(inv, job))
    )
    monkeypatch.setattr(InvestigationService, "get_hypotheses", AsyncMock(return_value=[diag]))
    monkeypatch.setattr(InvestigationService, "get_verification", AsyncMock(return_value=ver))
    monkeypatch.setattr(
        InvestigationService, "list_agent_executions", AsyncMock(return_value=[run])
    )
    monkeypatch.setattr(InvestigationService, "get_agent_execution", AsyncMock(return_value=run))

    with TestClient(app) as client:
        # Investigation endpoints.
        r1 = client.post(f"/api/v1/incidents/{inc_id}/investigations?workspace_id={ws_id}", json={})
        assert r1.status_code == 202
        assert r1.json()["approval_required"] is True
        assert r1.json()["remediation_executed"] is False

        assert (
            client.get(f"/api/v1/investigations/{inv_id}?workspace_id={ws_id}").status_code == 200
        )
        assert (
            client.get(f"/api/v1/investigations/{inv_id}/status?workspace_id={ws_id}").status_code
            == 200
        )
        assert (
            client.post(f"/api/v1/investigations/{inv_id}/retry?workspace_id={ws_id}").status_code
            == 202
        )
        assert (
            client.get(f"/api/v1/investigations/{inv_id}/evidence?workspace_id={ws_id}").status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/investigations/{inv_id}/hypotheses?workspace_id={ws_id}"
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/investigations/{inv_id}/diagnosis?workspace_id={ws_id}"
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/investigations/{inv_id}/verification?workspace_id={ws_id}"
            ).status_code
            == 200
        )

        # Agent endpoints — static /executions MUST NOT be swallowed by /{agent_id}.
        assert len(client.get("/api/v1/agents").json()["items"]) == 5
        exec_list = client.get(f"/api/v1/agents/executions?workspace_id={ws_id}")
        assert exec_list.status_code == 200
        assert exec_list.json()["items"][0]["agent_name"] == "diagnosis"
        assert (
            client.get(f"/api/v1/agents/executions/{run_id}?workspace_id={ws_id}").status_code
            == 200
        )
        assert client.get("/api/v1/agents/diagnosis").status_code == 200
        assert (
            client.get(f"/api/v1/agents/diagnosis/status?workspace_id={ws_id}").status_code == 200
        )
        assert client.get("/api/v1/agents/unknown").status_code == 404

    with pytest.raises(NotFoundError):
        raise NotFoundError("ok")
