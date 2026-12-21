"""Offline unit tests for repositories, pagination, scoping, and Unit of Work."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from tests.fixtures.seed import build_synthetic_seed

from ev_masre_core.persistence import UnitOfWork
from ev_masre_core.persistence.enums import AuditOutcome, OutboxStatus
from ev_masre_core.persistence.models import (
    AuditEvent,
    Diagnosis,
    EvidenceBundle,
    IncidentEvent,
    JobRecord,
    OutboxEvent,
    Policy,
    PolicyDecision,
    RecoveryCheck,
    Report,
    VerificationResult,
)
from ev_masre_core.persistence.models.investigations import AgentExecutionRun
from ev_masre_core.persistence.models.safety import ApprovalDecision, ApprovalRequest
from ev_masre_core.persistence.models.workflow import IdempotencyKey
from ev_masre_core.persistence.repositories import (
    AuditRepository,
    PaginationParams,
    not_found,
    translate_integrity_error,
)
from ev_masre_core.shared.errors import ConflictError, NotFoundError


class _FakeScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None

    def scalars(self) -> _FakeScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)


class _FakeAsyncSession:
    def __init__(
        self,
        *,
        query_rows: list[Any] | None = None,
        flush_error: Exception | None = None,
    ) -> None:
        self.added: list[Any] = []
        self.executed: list[Any] = []
        self.flushed = 0
        self.committed = 0
        self.rolled_back = 0
        self._query_rows = query_rows or []
        self._flush_error = flush_error

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1
        if self._flush_error is not None:
            raise self._flush_error

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1

    async def execute(self, stmt: Any) -> _FakeScalarResult:
        self.executed.append(stmt)
        return _FakeScalarResult(self._query_rows)


def test_pagination_bounds_and_error_helpers() -> None:
    p = PaginationParams(limit=50, offset=10)
    assert p.limit == 50
    assert p.offset == 10

    with pytest.raises(ValueError, match="limit"):
        PaginationParams(limit=0)
    with pytest.raises(ValueError, match="limit"):
        PaginationParams(limit=201)
    with pytest.raises(ValueError, match="offset"):
        PaginationParams(offset=-1)

    err = translate_integrity_error(IntegrityError("stmt", {}, Exception("dup")), entity="incident")
    assert isinstance(err, ConflictError)
    assert err.code == "integrity_conflict"
    nf = not_found("Incident")
    assert isinstance(nf, NotFoundError)


def test_append_only_repositories_expose_no_update_or_delete() -> None:
    for method in ("update", "delete", "remove", "purge", "clear"):
        assert not hasattr(AuditRepository, method)


async def test_unit_of_work_atomic_domain_outbox_audit_and_rollback() -> None:
    seed = build_synthetic_seed()
    session = _FakeAsyncSession()

    async with UnitOfWork(session) as uow:  # type: ignore[arg-type]
        await uow.incidents.add(seed.incident_alpha)
        await uow.outbox.add(
            OutboxEvent(
                workspace_id=seed.workspace_alpha.id,
                stream_name="stream:investigations",
                event_type="incident.created",
                aggregate_type="incident",
                aggregate_id=seed.incident_alpha.id,
                payload={"incident_id": str(seed.incident_alpha.id)},
                correlation_id=seed.incident_alpha.correlation_id,
                status=OutboxStatus.PENDING.value,
                available_at=datetime.now(tz=UTC),
            )
        )
        await uow.audit.append(
            AuditEvent(
                workspace_id=seed.workspace_alpha.id,
                actor_type="user",
                actor_id=seed.user_alpha.id,
                action="incident.create",
                resource_type="incident",
                resource_id=seed.incident_alpha.id,
                correlation_id=seed.incident_alpha.correlation_id,
                outcome=AuditOutcome.SUCCESS.value,
                occurred_at=datetime.now(tz=UTC),
            )
        )
        assert session.committed == 0  # zero hidden commits!
        await uow.commit()

    assert session.committed == 1
    assert session.flushed == 3
    assert len(session.added) == 3

    # Exception inside UnitOfWork rolls back automatically.
    failing_session = _FakeAsyncSession()
    with pytest.raises(RuntimeError, match="boom"):
        async with UnitOfWork(failing_session) as uow:  # type: ignore[arg-type]
            await uow.workspaces.add(seed.workspace_alpha)
            raise RuntimeError("boom")
    assert failing_session.rolled_back == 1
    assert failing_session.committed == 0


async def test_repository_scoping_and_pagination_queries() -> None:
    seed = build_synthetic_seed()
    now = datetime.now(tz=UTC)
    session = _FakeAsyncSession(query_rows=[seed.incident_alpha, seed.incident_alpha])
    uow = UnitOfWork(session)  # type: ignore[arg-type]

    page = await uow.incidents.list_by_project(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        status="open",
        severity="high",
        pagination=PaginationParams(limit=1, offset=0),
    )
    assert len(page.items) == 1
    assert page.has_more is True
    sql_text = str(session.executed[-1])
    assert "incidents.workspace_id" in sql_text
    assert "incidents.project_id" in sql_text

    # Cover remaining scoped repositories without hidden commits.
    await uow.users.add(seed.user_alpha)
    await uow.users.get_by_id(seed.user_alpha.id)
    await uow.users.get_by_email(seed.user_alpha.email)
    await uow.workspaces.add(seed.workspace_alpha)
    await uow.workspaces.get_by_id(seed.workspace_alpha.id)
    await uow.workspaces.get_by_slug(seed.workspace_alpha.slug)
    await uow.projects.add(seed.project_alpha)
    await uow.projects.get_by_id(
        workspace_id=seed.workspace_alpha.id, project_id=seed.project_alpha.id
    )
    await uow.projects.list_by_workspace(workspace_id=seed.workspace_alpha.id)
    await uow.incidents.get_by_id(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        incident_id=seed.incident_alpha.id,
    )
    await uow.incidents.append_event(
        IncidentEvent(
            workspace_id=seed.workspace_alpha.id,
            incident_id=seed.incident_alpha.id,
            event_type="created",
            actor_type="system",
            occurred_at=now,
        )
    )
    await uow.incidents.list_events(
        workspace_id=seed.workspace_alpha.id, incident_id=seed.incident_alpha.id
    )
    await uow.evidence.add_record(seed.evidence_alpha)
    await uow.evidence.add_bundle(
        EvidenceBundle(workspace_id=seed.workspace_alpha.id, incident_id=seed.incident_alpha.id)
    )
    await uow.evidence.list_by_incident(
        workspace_id=seed.workspace_alpha.id,
        incident_id=seed.incident_alpha.id,
        source_agent="telemetry",
    )
    await uow.investigations.add(seed.investigation_alpha)
    await uow.investigations.get_by_id(
        workspace_id=seed.workspace_alpha.id, investigation_id=seed.investigation_alpha.id
    )
    await uow.investigations.list_by_incident(
        workspace_id=seed.workspace_alpha.id, incident_id=seed.incident_alpha.id
    )
    await uow.investigations.add_agent_run(
        AgentExecutionRun(
            workspace_id=seed.workspace_alpha.id,
            investigation_id=seed.investigation_alpha.id,
            agent_name="telemetry",
            status="success",
        )
    )
    await uow.investigations.add_diagnosis(
        Diagnosis(
            workspace_id=seed.workspace_alpha.id,
            investigation_id=seed.investigation_alpha.id,
            incident_id=seed.incident_alpha.id,
            rank=1,
            title="Timeout",
            root_cause_summary="Pool timeout",
            confidence_score=Decimal("0.850"),
            confidence_level="high",
        )
    )
    await uow.investigations.add_verification_result(
        VerificationResult(
            workspace_id=seed.workspace_alpha.id,
            investigation_id=seed.investigation_alpha.id,
            verdict="verified",
            calibrated_confidence=Decimal("0.850"),
        )
    )
    pol = Policy(workspace_id=seed.workspace_alpha.id, name="default", version=1)
    await uow.policies.add_policy(pol)
    await uow.policies.append_decision(
        PolicyDecision(
            workspace_id=seed.workspace_alpha.id,
            policy_id=pol.id or uuid4(),
            policy_version=1,
            remediation_action_id=seed.remediation_alpha.id,
            decision="require_approval",
            phase="proposal",
            evaluated_at=now,
        )
    )
    req = ApprovalRequest(
        workspace_id=seed.workspace_alpha.id,
        incident_id=seed.incident_alpha.id,
        remediation_action_id=seed.remediation_alpha.id,
        action_params_hash=seed.remediation_alpha.params_hash,
        expires_at=now,
    )
    await uow.approvals.add_request(req)
    await uow.approvals.get_request(
        workspace_id=seed.workspace_alpha.id, approval_request_id=req.id or uuid4()
    )
    await uow.approvals.append_decision(
        ApprovalDecision(
            workspace_id=seed.workspace_alpha.id,
            approval_request_id=req.id or uuid4(),
            approver_id=seed.user_alpha.id,
            decision="approve",
            action_params_hash=seed.remediation_alpha.params_hash,
            decided_at=now,
        )
    )
    await uow.remediations.add_action(seed.remediation_alpha)
    await uow.remediations.get_action(
        workspace_id=seed.workspace_alpha.id, remediation_action_id=seed.remediation_alpha.id
    )
    await uow.remediations.append_recovery_check(
        RecoveryCheck(
            workspace_id=seed.workspace_alpha.id,
            incident_id=seed.incident_alpha.id,
            remediation_action_id=seed.remediation_alpha.id,
            check_type="health_probe",
            checked_at=now,
        )
    )
    await uow.remediations.list_recovery_checks(
        workspace_id=seed.workspace_alpha.id, remediation_action_id=seed.remediation_alpha.id
    )
    await uow.audit.list_by_workspace(workspace_id=seed.workspace_alpha.id)
    await uow.outbox.list_pending(limit=10)
    await uow.jobs.add(JobRecord(job_type="investigation", correlation_id="c-1"))
    await uow.idempotency.add(
        IdempotencyKey(
            scope_key="ws:route:k1",
            request_hash="a" * 64,
            expires_at=now,
        )
    )
    await uow.idempotency.get_by_scope_key("ws:route:k1")
    await uow.reports.add(
        Report(workspace_id=seed.workspace_alpha.id, incident_id=seed.incident_alpha.id)
    )
    # Phase 4 identity/session/reset/member repositories
    await uow.roles.add(seed.role_operator)
    await uow.roles.get_by_id(seed.role_operator.id)
    await uow.roles.get_by_name("operator")
    await uow.sessions.get_by_id(uuid4())
    await uow.sessions.get_by_digest_for_update("a" * 64)
    await uow.sessions.revoke_family(family_id=uuid4(), revoked_at=now)
    await uow.sessions.revoke_all_for_user(user_id=seed.user_alpha.id, revoked_at=now)
    await uow.password_resets.get_by_digest_for_update("b" * 64)
    await uow.workspaces.list_for_user(user_id=seed.user_alpha.id)
    await uow.workspace_members.add(seed.member_alpha)
    await uow.workspace_members.get_by_id(
        workspace_id=seed.workspace_alpha.id, member_id=seed.member_alpha.id
    )
    await uow.workspace_members.count_active_by_role(
        workspace_id=seed.workspace_alpha.id, role_name="admin"
    )
    await uow.projects.get_by_id_unchecked(seed.project_alpha.id)
    await uow.projects.get_member_role(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        user_id=seed.user_alpha.id,
    )
    # Phase 5 integration & credential repositories
    from ev_masre_core.persistence.models.integrations import Integration, IntegrationCredential

    integ = Integration(
        workspace_id=seed.workspace_alpha.id,
        provider_type="prometheus",
        name="prom",
        endpoint_url="https://prom.example.com",
    )
    await uow.integrations.add(integ)
    await uow.integrations.get_by_id_unchecked(integ.id or uuid4())
    await uow.integrations.get_by_id(
        workspace_id=seed.workspace_alpha.id, integration_id=integ.id or uuid4()
    )
    await uow.integrations.list_by_workspace(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        provider_type="prometheus",
    )
    await uow.integrations.list_enabled_for_user(user_id=seed.user_alpha.id)
    await uow.integration_credentials.add(
        IntegrationCredential(
            workspace_id=seed.workspace_alpha.id,
            integration_id=integ.id or uuid4(),
            credential_ref="ref:1",
            key_version="v1",
            ciphertext=b"cipher",
            nonce=b"123456789012",
            aad_hash="c" * 64,
        )
    )
    await uow.integration_credentials.get_latest(
        workspace_id=seed.workspace_alpha.id, integration_id=integ.id or uuid4()
    )
    # Phase 6 watch & incident lookup repositories
    from ev_masre_core.persistence.models.integrations import (
        WatchCheckpoint,
        WatchEvent,
        WatchSession,
    )

    watch = WatchSession(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        integration_id=integ.id or uuid4(),
        service_name="checkout-api",
        poll_interval_sec=60,
    )
    await uow.watches.add(watch)
    await uow.watches.get_by_id_unchecked(watch.id or uuid4())
    await uow.watches.list_by_workspace(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        status="paused",
    )
    await uow.watches.add_checkpoint(
        WatchCheckpoint(
            workspace_id=seed.workspace_alpha.id,
            watch_session_id=watch.id or uuid4(),
            consecutive_failures=0,
        )
    )
    await uow.watches.get_checkpoint(
        workspace_id=seed.workspace_alpha.id, watch_session_id=watch.id or uuid4()
    )
    await uow.watches.append_event(
        WatchEvent(
            workspace_id=seed.workspace_alpha.id,
            watch_session_id=watch.id or uuid4(),
            event_type="watch.created",
            occurred_at=now,
        )
    )
    await uow.watches.list_events(
        workspace_id=seed.workspace_alpha.id, watch_session_id=watch.id or uuid4()
    )
    await uow.incidents.get_by_id_unchecked(seed.incident_alpha.id)
    await uow.incidents.get_active_by_dedup_key(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        dedup_key="dk",
    )
    await uow.incidents.list_by_workspace(
        workspace_id=seed.workspace_alpha.id,
        project_id=seed.project_alpha.id,
        status="open",
        severity="high",
    )
    assert session.committed == 0


async def test_repository_translates_integrity_error() -> None:
    seed = build_synthetic_seed()
    failing = _FakeAsyncSession(flush_error=IntegrityError("stmt", {}, Exception("unique")))
    uow = UnitOfWork(failing)  # type: ignore[arg-type]
    with pytest.raises(ConflictError):
        await uow.incidents.add(seed.incident_alpha)
