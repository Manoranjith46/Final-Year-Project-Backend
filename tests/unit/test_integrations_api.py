"""End-to-end offline API & security tests for all Phase 5 integration endpoints."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.app import create_app
from ev_masre_core.auth.tokens import create_access_token
from ev_masre_core.cache import RedisManager
from ev_masre_core.config import Environment, Settings
from ev_masre_core.integrations.connectors import build_default_provider_registry
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.integrations.service import IntegrationService
from ev_masre_core.persistence import PostgresManager
from ev_masre_core.persistence.enums import MembershipStatus
from ev_masre_core.persistence.models.identity import Role, User, UserSession, WorkspaceMember
from ev_masre_core.persistence.models.integrations import Integration, IntegrationCredential
from ev_masre_core.persistence.models.workflow import AuditEvent

_ENC_KEY = base64.urlsafe_b64encode(b"9" * 32).decode("ascii")


class _Store:
    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}
        self.roles: dict[UUID, Role] = {}
        self.sessions: dict[UUID, UserSession] = {}
        self.members: dict[UUID, WorkspaceMember] = {}
        self.integrations: dict[UUID, Integration] = {}
        self.credentials: list[IntegrationCredential] = []
        self.audits: list[AuditEvent] = []


class _FakeSession:
    def __init__(self, store: _Store) -> None:
        self._store = store

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _patch_uow(monkeypatch: Any, store: _Store) -> None:
    from ev_masre_core.persistence.repositories import base as repo_base
    from ev_masre_core.persistence.unit_of_work import UnitOfWork

    class _Users:
        async def get_by_id(self, uid: UUID) -> User | None:
            return store.users.get(uid)

    class _Sessions:
        async def get_by_id(self, sid: UUID) -> UserSession | None:
            return store.sessions.get(sid)

    class _Members:
        async def get_active_membership(
            self, *, workspace_id: UUID, user_id: UUID
        ) -> tuple[WorkspaceMember, Role] | None:
            for m in store.members.values():
                if (
                    m.workspace_id == workspace_id
                    and m.user_id == user_id
                    and m.status == MembershipStatus.ACTIVE.value
                ):
                    return (m, store.roles[m.role_id])
            return None

    class _Integrations:
        async def add(self, row: Integration) -> Integration:
            now = datetime.now(tz=UTC)
            row.created_at = now
            row.updated_at = now
            store.integrations[row.id] = row
            return row

        async def get_by_id_unchecked(self, iid: UUID) -> Integration | None:
            return store.integrations.get(iid)

        async def list_by_workspace(
            self,
            *,
            workspace_id: UUID,
            project_id: UUID | None = None,
            provider_type: str | None = None,
            pagination: repo_base.PaginationParams | None = None,
        ) -> repo_base.Page[Integration]:
            page = pagination or repo_base.PaginationParams()
            rows = [
                i
                for i in store.integrations.values()
                if i.workspace_id == workspace_id
                and (project_id is None or i.project_id == project_id)
                and (provider_type is None or i.provider_type == provider_type)
            ]
            return repo_base.Page(
                items=rows[page.offset : page.offset + page.limit],
                limit=page.limit,
                offset=page.offset,
                has_more=len(rows) > page.offset + page.limit,
            )

        async def list_enabled_for_user(self, *, user_id: UUID) -> list[Integration]:
            ws_ids = {m.workspace_id for m in store.members.values() if m.user_id == user_id}
            return [i for i in store.integrations.values() if i.workspace_id in ws_ids]

    class _Creds:
        async def add(self, row: IntegrationCredential) -> IntegrationCredential:
            row.id = row.id or uuid4()
            row.created_at = datetime.now(tz=UTC)
            store.credentials.append(row)
            return row

        async def get_latest(
            self, *, workspace_id: UUID, integration_id: UUID
        ) -> IntegrationCredential | None:
            matches = [
                c
                for c in store.credentials
                if c.workspace_id == workspace_id and c.integration_id == integration_id
            ]
            return matches[-1] if matches else None

    class _Audits:
        async def append(self, e: AuditEvent) -> AuditEvent:
            store.audits.append(e)
            return e

    def _init(self: UnitOfWork, session: Any) -> None:
        self.session = session
        self.users = _Users()  # type: ignore[assignment]
        self.sessions = _Sessions()  # type: ignore[assignment]
        self.workspace_members = _Members()  # type: ignore[assignment]
        self.integrations = _Integrations()  # type: ignore[assignment]
        self.integration_credentials = _Creds()  # type: ignore[assignment]
        self.audit = _Audits()  # type: ignore[assignment]

    monkeypatch.setattr(UnitOfWork, "__init__", _init)


async def test_integrations_api_full_lifecycle_and_security(monkeypatch: Any) -> None:
    store = _Store()
    _patch_uow(monkeypatch, store)
    ws_a, ws_b = uuid4(), uuid4()
    now = datetime.now(tz=UTC)

    admin_role = Role(id=uuid4(), name="admin", is_system=True)
    viewer_role = Role(id=uuid4(), name="viewer", is_system=True)
    store.roles[admin_role.id] = admin_role
    store.roles[viewer_role.id] = viewer_role

    alice = User(
        id=uuid4(), email="a@ex.test", password_hash="x" * 30, full_name="A", is_active=True
    )
    bob = User(id=uuid4(), email="b@ex.test", password_hash="x" * 30, full_name="B", is_active=True)
    store.users[alice.id] = alice
    store.users[bob.id] = bob

    sess_a = UserSession(
        id=uuid4(),
        user_id=alice.id,
        refresh_token_digest="a" * 64,
        family_id=uuid4(),
        expires_at=now,
    )
    sess_b = UserSession(
        id=uuid4(), user_id=bob.id, refresh_token_digest="b" * 64, family_id=uuid4(), expires_at=now
    )
    store.sessions[sess_a.id] = sess_a
    store.sessions[sess_b.id] = sess_b
    store.members[uuid4()] = WorkspaceMember(
        id=uuid4(),
        workspace_id=ws_a,
        user_id=alice.id,
        role_id=admin_role.id,
        status=MembershipStatus.ACTIVE.value,
    )
    store.members[uuid4()] = WorkspaceMember(
        id=uuid4(),
        workspace_id=ws_b,
        user_id=bob.id,
        role_id=viewer_role.id,
        status=MembershipStatus.ACTIVE.value,
    )

    settings = Settings(
        environment=Environment.TEST,
        jwt_signing_key=SecretStr("int-test-strong-secret-key-at-least-32-bytes!!"),
        credential_encryption_key=SecretStr(_ENC_KEY),
        connector_max_retries=0,
    )
    registry = build_default_provider_registry()
    cipher = CredentialCipher(active_key_version="v1", keys_b64={"v1": _ENC_KEY})
    mock_transport = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"status": "success", "data": {"result": []}})
    )
    svc = IntegrationService(
        settings=settings,
        registry=registry,
        cipher=cipher,
        resolver=lambda _h, _p: ["93.184.216.34"],
        transport=mock_transport,
    )
    app = create_app(
        settings,
        postgres_manager=PostgresManager(settings),
        redis_manager=RedisManager(settings),
        provider_registry=registry,
        integration_service=svc,
        configure_app_logging=False,
    )

    async def _override_session() -> AsyncIterator[Any]:
        yield _FakeSession(store)

    app.dependency_overrides[get_db_session] = _override_session
    tok_a, _ = create_access_token(settings, user_id=alice.id, session_id=sess_a.id)
    tok_b, _ = create_access_token(settings, user_id=bob.id, session_id=sess_b.id)
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Provider discovery shows only implemented read-only adapters.
        providers = await client.get("/api/v1/integrations/providers", headers=hdr_a)
        assert providers.status_code == 200
        assert [p["provider_type"] for p in providers.json()] == ["github", "loki", "prometheus"]

        # Create integration; credentials write-only & encrypted in DB.
        created = await client.post(
            "/api/v1/integrations",
            headers=hdr_a,
            json={
                "workspace_id": str(ws_a),
                "provider_type": "prometheus",
                "name": "Prod Prom",
                "endpoint_url": "https://prom.example.com",
                "permissions_scope": {"read": ["metrics:read"]},
                "scoped_resources": {"services": ["checkout-api"]},
                "credentials": {"bearer_token": "UltraSecretPromTok"},
            },
        )
        assert created.status_code == 201
        assert "UltraSecretPromTok" not in created.text
        int_id = created.json()["id"]
        assert created.json()["health_status"] == "unknown"
        assert b"UltraSecretPromTok" not in store.credentials[0].ciphertext

        # Cross-workspace isolation (Bob gets 404).
        assert (
            await client.get(f"/api/v1/integrations/{int_id}", headers=hdr_b)
        ).status_code == 404

        # List, get, update, test connection, rotate credentials, status, archive.
        listed = await client.get(f"/api/v1/integrations?workspace_id={ws_a}", headers=hdr_a)
        assert listed.status_code == 200
        assert len(listed.json()["items"]) == 1

        got = await client.get(f"/api/v1/integrations/{int_id}", headers=hdr_a)
        assert got.status_code == 200

        updated = await client.patch(
            f"/api/v1/integrations/{int_id}",
            headers=hdr_a,
            json={"name": "Prom Updated"},
        )
        assert updated.status_code == 200

        # Cannot spoof health_status via PATCH.
        spoof = await client.patch(
            f"/api/v1/integrations/{int_id}",
            headers=hdr_a,
            json={"health_status": "healthy"},
        )
        assert spoof.status_code == 422

        probed = await client.post(f"/api/v1/integrations/{int_id}/test", headers=hdr_a)
        assert probed.status_code == 200
        assert probed.json()["status"] == "verified"

        rotated = await client.post(
            f"/api/v1/integrations/{int_id}/rotate-credentials",
            headers=hdr_a,
            json={"credentials": {"bearer_token": "NewSecretPromTok"}},
        )
        assert rotated.status_code == 200
        assert "NewSecretPromTok" not in rotated.text
        assert rotated.json()["health_status"] == "unknown"

        status_resp = await client.get("/api/v1/system/integrations/status", headers=hdr_a)
        assert status_resp.status_code == 200
        assert status_resp.json()["items"][0]["status_source"] == "stored_last_probe"

        assert (
            await client.delete(f"/api/v1/integrations/{int_id}", headers=hdr_a)
        ).status_code == 204
        assert store.integrations[UUID(int_id)].is_enabled is False
        audit_blob = str([a.event_metadata for a in store.audits])
        assert "UltraSecretPromTok" not in audit_blob
        assert "NewSecretPromTok" not in audit_blob
