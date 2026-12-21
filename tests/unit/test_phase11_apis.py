"""API tests for Phase 11 Reports (5 endpoints) and Audit (3 endpoints)."""

from __future__ import annotations

from datetime import UTC, datetime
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
from ev_masre_core.persistence.enums import ReportFormat, ReportStatus
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord, Report
from ev_masre_core.reports.service import ReportService


class _FakeSession:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def test_reports_and_audit_rest_apis(monkeypatch: pytest.MonkeyPatch) -> None:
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
    rep_id = uuid4()
    ev_id = uuid4()
    now = datetime.now(tz=UTC)
    fake_user = SimpleNamespace(id=uuid4())
    session = _FakeSession()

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

    report = Report(
        id=rep_id,
        workspace_id=ws_id,
        incident_id=inc_id,
        format=ReportFormat.PDF.value,
        status=ReportStatus.READY.value,
        storage_uri="internal/secret/path.pdf",
        content_json={"size_bytes": 128, "sha256": "a" * 64},
        generated_by=fake_user.id,
        created_at=now,
    )
    job = JobRecord(id=uuid4(), workspace_id=ws_id, job_type="report.generate", correlation_id="c")
    audit_ev = AuditEvent(
        id=ev_id,
        workspace_id=ws_id,
        actor_type="user",
        actor_id=fake_user.id,
        action="report.requested",
        resource_type="report",
        resource_id=inc_id,
        correlation_id="corr-1",
        outcome="success",
        event_metadata={},
        occurred_at=now,
    )

    monkeypatch.setattr(ReportService, "request_report", AsyncMock(return_value=(report, job)))
    monkeypatch.setattr(
        ReportService,
        "list_reports",
        AsyncMock(return_value=SimpleNamespace(items=[report], has_more=False)),
    )
    monkeypatch.setattr(ReportService, "get_report", AsyncMock(return_value=report))
    monkeypatch.setattr(
        ReportService,
        "download_report",
        AsyncMock(return_value=(b"%PDF-1.4\nok", "application/pdf", "pdf")),
    )
    monkeypatch.setattr(ReportService, "delete_report", AsyncMock(return_value=None))
    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.workflow.AuditRepository.list_filtered",
        AsyncMock(return_value=SimpleNamespace(items=[audit_ev], has_more=False)),
    )
    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.workflow.AuditRepository.get_by_id",
        AsyncMock(return_value=audit_ev),
    )

    with TestClient(app) as client:
        # 5 Report endpoints.
        r_create = client.post(
            f"/api/v1/reports?workspace_id={ws_id}",
            json={"incident_id": str(inc_id), "format": "pdf"},
        )
        assert r_create.status_code == 202

        r_list = client.get(f"/api/v1/reports?workspace_id={ws_id}")
        assert r_list.status_code == 200
        assert r_list.json()["page"] == 1
        assert r_list.json()["limit"] == 20
        assert "storage_uri" not in r_list.json()["items"][0]

        r_get = client.get(f"/api/v1/reports/{rep_id}?workspace_id={ws_id}")
        assert r_get.status_code == 200
        assert "storage_uri" not in r_get.json()

        r_dl = client.get(f"/api/v1/reports/{rep_id}/download?workspace_id={ws_id}")
        assert r_dl.status_code == 200
        assert r_dl.headers["content-type"] == "application/pdf"
        assert "attachment;" in r_dl.headers["content-disposition"]
        assert r_dl.content.startswith(b"%PDF-1.4")

        r_del = client.delete(f"/api/v1/reports/{rep_id}?workspace_id={ws_id}")
        assert r_del.status_code == 204

        # 3 Audit read-only endpoints.
        a_list = client.get(f"/api/v1/audit/events?workspace_id={ws_id}")
        assert a_list.status_code == 200
        assert a_list.json()["items"][0]["action"] == "report.requested"

        a_get = client.get(f"/api/v1/audit/events/{ev_id}?workspace_id={ws_id}")
        assert a_get.status_code == 200

        a_inc = client.get(f"/api/v1/audit/incidents/{inc_id}?workspace_id={ws_id}")
        assert a_inc.status_code == 200
        assert a_inc.json()["incident_id"] == str(inc_id)


async def test_report_service_end_to_end_lifecycle(tmp_path: Any) -> None:
    from ev_masre_core.persistence.models.incidents import Incident
    from ev_masre_core.reports.storage import LocalArtifactStore
    from ev_masre_core.shared.errors import ConflictError, NotFoundError

    class _Scalar:
        def __init__(self, items: list[Any]) -> None:
            self._items = items

        def scalars(self) -> Any:
            return self

        def all(self) -> list[Any]:
            return list(self._items)

        def scalar_one_or_none(self) -> Any:
            return self._items[0] if self._items else None

    class _MemSession:
        def __init__(self) -> None:
            self.added: list[Any] = []
            self.deleted: list[Any] = []
            self.objs: dict[tuple[type[Any], Any], Any] = {}
            self.queue: list[list[Any]] = []

        def add(self, obj: Any) -> None:
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()
            self.added.append(obj)
            self.objs[(type(obj), obj.id)] = obj

        async def delete(self, obj: Any) -> None:
            self.deleted.append(obj)

        async def flush(self) -> None:
            return None

        async def get(self, model: type[Any], pk: Any) -> Any:
            return self.objs.get((model, pk))

        async def execute(self, _stmt: Any) -> _Scalar:
            return _Scalar(self.queue.pop(0) if self.queue else [])

    ws_id = uuid4()
    actor_id = uuid4()
    now = datetime.now(tz=UTC)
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
        detected_at=now,
    )
    sess = _MemSession()
    sess.objs[(Incident, inc.id)] = inc
    store = LocalArtifactStore(tmp_path)
    svc = ReportService(artifact_store=store, environment="test")

    # Request report.
    sess.queue = [[inc]]
    report, job = await svc.request_report(
        sess,  # type: ignore[arg-type]
        workspace_id=ws_id,
        incident_id=inc.id,
        fmt=ReportFormat.PDF,
        include_evidence=True,
        include_audit=True,
        actor_id=actor_id,
        correlation_id="corr-rep",
    )
    assert report.status == ReportStatus.QUEUED.value
    assert job.job_type == "report.generate"

    # Cannot download before ready.
    sess.queue = [[report]]
    with pytest.raises(ConflictError):
        await svc.download_report(
            sess,  # type: ignore[arg-type]
            workspace_id=ws_id,
            report_id=report.id,
            actor_id=actor_id,
            correlation_id="c",
        )

    # Generate artifact (empty lists for related queries).
    sess.queue = [[] for _ in range(9)]
    generated = await svc.generate_report_artifact(
        sess,  # type: ignore[arg-type]
        report=report,
        correlation_id="corr-gen",
    )
    assert generated.status == ReportStatus.READY.value
    assert generated.storage_uri is not None

    # Download verified artifact.
    sess.queue = [[report]]
    data, media_type, ext = await svc.download_report(
        sess,  # type: ignore[arg-type]
        workspace_id=ws_id,
        report_id=report.id,
        actor_id=actor_id,
        correlation_id="corr-dl",
    )
    assert data.startswith(b"%PDF-1.4")
    assert media_type == "application/pdf"
    assert ext == "pdf"

    # Delete report preserves source incident.
    sess.queue = [[report]]
    await svc.delete_report(
        sess,  # type: ignore[arg-type]
        workspace_id=ws_id,
        report_id=report.id,
        actor_id=actor_id,
        correlation_id="corr-del",
    )
    assert report in sess.deleted
    assert inc not in sess.deleted

    # Missing report raises NotFoundError.
    sess.queue = [[]]
    with pytest.raises(NotFoundError):
        await svc.get_report(sess, workspace_id=ws_id, report_id=uuid4())  # type: ignore[arg-type]
