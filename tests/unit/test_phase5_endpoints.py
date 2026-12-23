"""Unit tests for Phase 5 dashboard, investigations list, and integration permissions."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.app import create_app
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.config.settings import Environment, Settings


def _make_user() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        email="owner@example.com",
        password_hash="not-used-placeholder-hash",
        full_name="Phase 5 Tester",
        is_active=True,
        is_verified=True,
    )


def _scalar_result(value: object) -> MagicMock:
    res = MagicMock()
    res.scalar_one.return_value = value
    res.scalar_one_or_none.return_value = value
    res.first.return_value = value
    scalars = MagicMock()
    scalars.all.return_value = value if isinstance(value, list) else []
    res.scalars.return_value = scalars
    return res


def _build_app(session: object, user: object):  # type: ignore[no-untyped-def]
    app = create_app(Settings(environment=Environment.TEST))

    async def _override_db() -> AsyncIterator[object]:
        yield session

    async def _override_user() -> object:
        return user

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    return app


@pytest.mark.asyncio
async def test_dashboard_summary_and_list_investigations() -> None:
    user = _make_user()
    ws_id = uuid4()
    proj_id = uuid4()
    inc_id = uuid4()
    role = SimpleNamespace(id=uuid4(), name="operator")
    membership = SimpleNamespace(
        id=uuid4(), workspace_id=ws_id, user_id=user.id, role_id=role.id, status="active"
    )
    inv = SimpleNamespace(
        id=uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        incident_id=inc_id,
        trace_id="trace-p5",
        contract_version="1.0",
        status="completed",
        ai_status="completed",
        verification_verdict="verified",
        confidence_score=0.85,
        confidence_level="high",
        summary="Root cause found",
        model_provider="offline",
        model_name="offline-model",
        refinement_attempts=0,
        approval_required=True,
        remediation_executed=False,
        total_duration_ms=42.0,
        token_usage={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
        failure_category=None,
        warnings=[],
        errors=[],
        started_at=datetime.now(tz=UTC),
        completed_at=datetime.now(tz=UTC),
    )

    class _Session:
        def __init__(self) -> None:
            self._calls = 0
            self.flush = AsyncMock()
            self.commit = AsyncMock()
            self.rollback = AsyncMock()

        async def execute(self, stmt: object, *args: object, **kwargs: object) -> MagicMock:
            _ = (stmt, args, kwargs)
            self._calls += 1
            if self._calls == 1:
                return _scalar_result((membership, role))
            if self._calls <= 7:
                return _scalar_result(self._calls - 1)
            if self._calls == 8:
                return _scalar_result((membership, role))
            return _scalar_result([inv])

    app = _build_app(_Session(), user)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r_dash = await client.get(f"/api/v1/dashboard/summary?workspace_id={ws_id}")
        assert r_dash.status_code == 200
        body = r_dash.json()
        assert body["workspace_id"] == str(ws_id)
        assert body["total_incidents"] == 1

        r_inv = await client.get(f"/api/v1/investigations?workspace_id={ws_id}&limit=10")
        assert r_inv.status_code == 200
        items = r_inv.json()["items"]
        assert len(items) == 1
        assert items[0]["approval_required"] is True
        assert items[0]["remediation_executed"] is False


@pytest.mark.asyncio
async def test_update_integration_permissions_authorized_and_denied() -> None:
    user = _make_user()
    ws_id = uuid4()
    now = datetime.now(tz=UTC)
    integ = SimpleNamespace(
        id=uuid4(),
        workspace_id=ws_id,
        project_id=None,
        provider_type="prometheus",
        name="prom-main",
        endpoint_url="https://prom.example.com",
        is_enabled=True,
        permissions_scope={"metrics": "read"},
        scoped_resources={"services": ["svc-a"]},
        config={},
        health_status="unknown",
        last_checked_at=None,
        created_at=now,
        updated_at=now,
    )
    owner_role = SimpleNamespace(id=uuid4(), name="admin")
    viewer_role = SimpleNamespace(id=uuid4(), name="viewer")
    membership = SimpleNamespace(
        id=uuid4(), workspace_id=ws_id, user_id=user.id, role_id=owner_role.id, status="active"
    )

    class _PermSession:
        def __init__(self, role_to_return: object | None) -> None:
            self._role = role_to_return
            self._call = 0
            self.flush = AsyncMock()
            self.commit = AsyncMock()
            self.rollback = AsyncMock()

        async def get(self, model: object, ident: object, **kwargs: object) -> object:
            _ = (model, ident, kwargs)
            return integ

        async def execute(self, stmt: object, *args: object, **kwargs: object) -> MagicMock:
            _ = (stmt, args, kwargs)
            self._call += 1
            if self._call == 1:
                return _scalar_result(integ)
            if self._role is None:
                return _scalar_result(None)
            return _scalar_result((membership, self._role))

    app_ok = _build_app(_PermSession(owner_role), user)
    async with AsyncClient(
        transport=ASGITransport(app=app_ok), base_url="http://testserver"
    ) as client:
        r_ok = await client.put(
            f"/api/v1/integrations/{integ.id}/permissions",
            json={
                "permissions_scope": {"metrics": "read", "logs": "read"},
                "scoped_resources": {"services": ["svc-a", "svc-b"]},
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["permissions_scope"] == {"metrics": "read", "logs": "read"}

    app_deny = _build_app(_PermSession(viewer_role), user)
    async with AsyncClient(
        transport=ASGITransport(app=app_deny), base_url="http://testserver"
    ) as client:
        r_403 = await client.put(
            f"/api/v1/integrations/{integ.id}/permissions",
            json={"permissions_scope": {"metrics": "read"}},
        )
        assert r_403.status_code == 403

    app_none = _build_app(_PermSession(None), user)
    async with AsyncClient(
        transport=ASGITransport(app=app_none), base_url="http://testserver"
    ) as client:
        r_404 = await client.put(
            f"/api/v1/integrations/{integ.id}/permissions",
            json={"permissions_scope": {"metrics": "read"}},
        )
        assert r_404.status_code == 404
