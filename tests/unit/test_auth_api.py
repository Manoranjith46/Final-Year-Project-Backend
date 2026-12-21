"""Offline API & security tests for Auth, Workspaces, Memberships, and Projects."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.app import create_app
from ev_masre_core.auth.notifications import RecordingPasswordResetNotifier
from ev_masre_core.cache import RedisManager
from ev_masre_core.config import Environment, Settings
from ev_masre_core.persistence import PostgresManager
from ev_masre_core.persistence.enums import MembershipStatus, WorkspaceStatus
from ev_masre_core.persistence.models.identity import (
    PasswordResetToken,
    Project,
    Role,
    User,
    UserSession,
    Workspace,
    WorkspaceMember,
)
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.shared.errors import ConflictError


class _FakeEvalRedis:
    """In-memory Redis double supporting PING, eval() rate-limit, and aclose."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def ping(self) -> bool:
        return True

    async def eval(self, _script: str, _numkeys: int, key: str, window: int) -> list[int]:
        self.counts[key] = self.counts.get(key, 0) + 1
        return [self.counts[key], window]

    async def aclose(self) -> None:
        return None


class _MemoryStore:
    """Tiny in-memory backing store enabling realistic FastAPI auth/RBAC tests."""

    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}
        self.roles: dict[UUID, Role] = {}
        self.sessions: dict[UUID, UserSession] = {}
        self.resets: dict[UUID, PasswordResetToken] = {}
        self.workspaces: dict[UUID, Workspace] = {}
        self.members: dict[UUID, WorkspaceMember] = {}
        self.projects: dict[UUID, Project] = {}
        self.audits: list[AuditEvent] = []


class _FakeSession:
    def __init__(self, store: _MemoryStore) -> None:
        self._store = store

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()
        now = datetime.now(tz=UTC)
        if hasattr(obj, "created_at") and obj.created_at is None:
            obj.created_at = now
        if hasattr(obj, "updated_at") and obj.updated_at is None:
            obj.updated_at = now
        if isinstance(obj, User):
            if any(u.email == obj.email and u.id != obj.id for u in self._store.users.values()):
                raise ConflictError("Duplicate email.", code="integrity_conflict")
            self._store.users[obj.id] = obj
        elif isinstance(obj, Role):
            self._store.roles[obj.id] = obj
        elif isinstance(obj, UserSession):
            self._store.sessions[obj.id] = obj
        elif isinstance(obj, PasswordResetToken):
            self._store.resets[obj.id] = obj
        elif isinstance(obj, Workspace):
            self._store.workspaces[obj.id] = obj
        elif isinstance(obj, WorkspaceMember):
            self._store.members[obj.id] = obj
        elif isinstance(obj, Project):
            if obj.default_config is None:
                obj.default_config = {}
            self._store.projects[obj.id] = obj
        elif isinstance(obj, AuditEvent):
            self._store.audits.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _patch_uow(monkeypatch: Any, store: _MemoryStore) -> None:
    """Wire UnitOfWork repositories directly against ``_MemoryStore`` for API tests."""
    from ev_masre_core.persistence.repositories import base as repo_base
    from ev_masre_core.persistence.unit_of_work import UnitOfWork

    class _FakeUsers:
        async def add(self, u: User) -> User:
            _FakeSession(store).add(u)
            return u

        async def get_by_id(self, uid: UUID) -> User | None:
            return store.users.get(uid)

        async def get_by_email(self, email: str) -> User | None:
            return next((u for u in store.users.values() if u.email == email), None)

    class _FakeRoles:
        async def add(self, r: Role) -> Role:
            _FakeSession(store).add(r)
            return r

        async def get_by_id(self, rid: UUID) -> Role | None:
            return store.roles.get(rid)

        async def get_by_name(self, name: str) -> Role | None:
            return next((r for r in store.roles.values() if r.name == name), None)

    class _FakeSessions:
        async def add(self, s: UserSession) -> UserSession:
            _FakeSession(store).add(s)
            return s

        async def get_by_id(self, sid: UUID) -> UserSession | None:
            return store.sessions.get(sid)

        async def get_by_digest_for_update(self, digest: str) -> UserSession | None:
            return next(
                (s for s in store.sessions.values() if s.refresh_token_digest == digest), None
            )

        async def revoke_family(self, *, family_id: UUID, revoked_at: datetime) -> None:
            for s in store.sessions.values():
                if s.family_id == family_id and s.revoked_at is None:
                    s.revoked_at = revoked_at

        async def revoke_all_for_user(self, *, user_id: UUID, revoked_at: datetime) -> None:
            for s in store.sessions.values():
                if s.user_id == user_id and s.revoked_at is None:
                    s.revoked_at = revoked_at

    class _FakeResets:
        async def add(self, r: PasswordResetToken) -> PasswordResetToken:
            _FakeSession(store).add(r)
            return r

        async def get_by_digest_for_update(self, digest: str) -> PasswordResetToken | None:
            return next((r for r in store.resets.values() if r.token_digest == digest), None)

    class _FakeWorkspaces:
        async def add(self, w: Workspace) -> Workspace:
            _FakeSession(store).add(w)
            return w

        async def get_by_id(self, wid: UUID) -> Workspace | None:
            return store.workspaces.get(wid)

        async def list_for_user(
            self, *, user_id: UUID, pagination: repo_base.PaginationParams | None = None
        ) -> repo_base.Page[Workspace]:
            page = pagination or repo_base.PaginationParams()
            allowed_ids = {
                m.workspace_id
                for m in store.members.values()
                if m.user_id == user_id and m.status == MembershipStatus.ACTIVE.value
            }
            items = [
                w
                for w in store.workspaces.values()
                if w.id in allowed_ids and w.status != WorkspaceStatus.ARCHIVED.value
            ]
            return repo_base.Page(
                items=items[page.offset : page.offset + page.limit],
                limit=page.limit,
                offset=page.offset,
                has_more=len(items) > page.offset + page.limit,
            )

    class _FakeMembers:
        async def add(self, m: WorkspaceMember) -> WorkspaceMember:
            _FakeSession(store).add(m)
            return m

        async def get_active_membership(
            self, *, workspace_id: UUID, user_id: UUID
        ) -> tuple[WorkspaceMember, Role] | None:
            for m in store.members.values():
                if (
                    m.workspace_id == workspace_id
                    and m.user_id == user_id
                    and m.status == MembershipStatus.ACTIVE.value
                ):
                    role = store.roles.get(m.role_id)
                    if role is not None:
                        return (m, role)
            return None

        async def get_by_id(self, *, workspace_id: UUID, member_id: UUID) -> WorkspaceMember | None:
            m = store.members.get(member_id)
            return m if m and m.workspace_id == workspace_id else None

        async def list_by_workspace(
            self, *, workspace_id: UUID, pagination: repo_base.PaginationParams | None = None
        ) -> repo_base.Page[tuple[WorkspaceMember, User, Role]]:
            page = pagination or repo_base.PaginationParams()
            rows = [
                (m, store.users[m.user_id], store.roles[m.role_id])
                for m in store.members.values()
                if m.workspace_id == workspace_id and m.status != MembershipStatus.REMOVED.value
            ]
            return repo_base.Page(
                items=rows[page.offset : page.offset + page.limit],
                limit=page.limit,
                offset=page.offset,
                has_more=len(rows) > page.offset + page.limit,
            )

        async def count_active_by_role(self, *, workspace_id: UUID, role_name: str) -> int:
            return sum(
                1
                for m in store.members.values()
                if m.workspace_id == workspace_id
                and m.status == MembershipStatus.ACTIVE.value
                and store.roles[m.role_id].name == role_name
            )

    class _FakeProjects:
        async def add(self, p: Project) -> Project:
            _FakeSession(store).add(p)
            return p

        async def get_by_id_unchecked(self, pid: UUID) -> Project | None:
            return store.projects.get(pid)

        async def get_member_role(
            self, *, workspace_id: UUID, project_id: UUID, user_id: UUID
        ) -> Role | None:
            _ = (workspace_id, project_id, user_id)
            return None

        async def list_by_workspace(
            self, *, workspace_id: UUID, pagination: repo_base.PaginationParams | None = None
        ) -> repo_base.Page[Project]:
            page = pagination or repo_base.PaginationParams()
            items = [p for p in store.projects.values() if p.workspace_id == workspace_id]
            return repo_base.Page(
                items=items[page.offset : page.offset + page.limit],
                limit=page.limit,
                offset=page.offset,
                has_more=len(items) > page.offset + page.limit,
            )

    class _FakeAudits:
        async def append(self, e: AuditEvent) -> AuditEvent:
            _FakeSession(store).add(e)
            return e

    def _init_fake_uow(self: UnitOfWork, session: Any) -> None:
        self.session = session
        self.users = _FakeUsers()  # type: ignore[assignment]
        self.roles = _FakeRoles()  # type: ignore[assignment]
        self.sessions = _FakeSessions()  # type: ignore[assignment]
        self.password_resets = _FakeResets()  # type: ignore[assignment]
        self.workspaces = _FakeWorkspaces()  # type: ignore[assignment]
        self.workspace_members = _FakeMembers()  # type: ignore[assignment]
        self.projects = _FakeProjects()  # type: ignore[assignment]
        self.audit = _FakeAudits()  # type: ignore[assignment]

    monkeypatch.setattr(UnitOfWork, "__init__", _init_fake_uow)


async def test_full_auth_workspace_project_lifecycle_and_security(monkeypatch: Any) -> None:
    store = _MemoryStore()
    _patch_uow(monkeypatch, store)
    notifier = RecordingPasswordResetNotifier()
    redis_double = _FakeEvalRedis()
    settings = Settings(
        environment=Environment.TEST,
        jwt_signing_key=SecretStr("api-test-strong-secret-key-at-least-32-bytes!!"),
        cors_allowed_origins=["https://app.example.test"],
        allowed_hosts=["testserver", "localhost"],
        auth_rate_limit_login_max=20,
        auth_rate_limit_register_max=20,
        auth_rate_limit_refresh_max=20,
        auth_rate_limit_reset_max=20,
    )
    app = create_app(
        settings,
        postgres_manager=PostgresManager(settings),
        redis_manager=RedisManager(settings, client_factory=lambda _s: redis_double),  # type: ignore[arg-type, return-value]
        password_reset_notifier=notifier,
        configure_app_logging=False,
    )
    app.state.redis.initialize()

    async def _override_session() -> AsyncIterator[Any]:
        yield _FakeSession(store)

    app.dependency_overrides[get_db_session] = _override_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://testserver") as client:
        # 1. Register Alice & Bob; duplicate rejected; password_hash never returned.
        reg_a = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "Alice@Example.test",
                "password": "AlicePassword123!",
                "full_name": "Alice SRE",
            },
        )
        assert reg_a.status_code == 201
        assert "password_hash" not in reg_a.text
        assert reg_a.json()["email"] == "alice@example.test"

        dup = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.test",
                "password": "AlicePassword123!",
                "full_name": "Dup Alice",
            },
        )
        assert dup.status_code == 409

        reg_b = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "bob@example.test",
                "password": "BobPassword123!",
                "full_name": "Bob SRE",
            },
        )
        assert reg_b.status_code == 201

        # 2. Login negative cases + valid login with HttpOnly cookie.
        bad_pw = await client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.test", "password": "WrongPassword123!"},
        )
        assert bad_pw.status_code == 401

        login_a = await client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.test", "password": "AlicePassword123!"},
        )
        assert login_a.status_code == 200
        tok_a = login_a.json()["access_token"]
        cookie_1 = login_a.cookies.get(settings.refresh_cookie_name)
        assert cookie_1 is not None
        assert "httponly" in login_a.headers["set-cookie"].lower()
        assert "secure" in login_a.headers["set-cookie"].lower()

        # /me requires valid Bearer token
        assert (await client.get("/api/v1/auth/me")).status_code == 401
        me_a = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_a}"})
        assert me_a.status_code == 200
        assert me_a.json()["email"] == "alice@example.test"

        # 3. Refresh rotation + replay detection revokes entire family.
        csrf_bad = await client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://evil.example"},
            cookies={settings.refresh_cookie_name: cookie_1},
        )
        assert csrf_bad.status_code == 403

        ref_ok = await client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://app.example.test"},
            cookies={settings.refresh_cookie_name: cookie_1},
        )
        assert ref_ok.status_code == 200
        tok_a2 = ref_ok.json()["access_token"]
        cookie_2 = ref_ok.cookies.get(settings.refresh_cookie_name)
        assert cookie_2 is not None and cookie_2 != cookie_1

        replay = await client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://app.example.test"},
            cookies={settings.refresh_cookie_name: cookie_1},
        )
        assert replay.status_code == 401
        assert replay.json()["error"]["code"] == "refresh_token_reused"

        # Replaying cookie_1 revoked cookie_2's family too!
        assert (
            await client.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "https://app.example.test"},
                cookies={settings.refresh_cookie_name: cookie_2},
            )
        ).status_code == 401

        # Re-login Alice & Bob for workspace/project isolation tests.
        login_a2 = await client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.test", "password": "AlicePassword123!"},
        )
        tok_alice = login_a2.json()["access_token"]
        hdr_alice = {"Authorization": f"Bearer {tok_alice}"}

        login_b = await client.post(
            "/api/v1/auth/login",
            json={"email": "bob@example.test", "password": "BobPassword123!"},
        )
        hdr_bob = {"Authorization": f"Bearer {login_b.json()['access_token']}"}

        # Old revoked access token fails /me immediately (session-checked!)
        assert (
            await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_a2}"})
        ).status_code == 401

        # 4. Workspace & membership & final-admin protection.
        ws_resp = await client.post(
            "/api/v1/workspaces",
            headers=hdr_alice,
            json={"slug": "alpha-ws", "name": "Alpha WS"},
        )
        assert ws_resp.status_code == 201
        ws_id = ws_resp.json()["id"]

        # Bob cannot access Alice's workspace (404 masked).
        assert (await client.get(f"/api/v1/workspaces/{ws_id}", headers=hdr_bob)).status_code == 404

        # List Alice's workspaces.
        assert len((await client.get("/api/v1/workspaces", headers=hdr_alice)).json()["items"]) == 1
        assert len((await client.get("/api/v1/workspaces", headers=hdr_bob)).json()["items"]) == 0

        # Add Bob as viewer; Bob cannot escalate or update workspace.
        add_bob = await client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            headers=hdr_alice,
            json={"email": "bob@example.test", "role_name": "viewer"},
        )
        assert add_bob.status_code == 201
        bob_member_id = add_bob.json()["id"]
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}",
                headers=hdr_bob,
                json={"name": "Hijacked"},
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}/members/{bob_member_id}",
                headers=hdr_bob,
                json={"role_name": "admin"},
            )
        ).status_code == 403

        # Final admin protection prevents removing Alice OR demoting Alice.
        members = (
            await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=hdr_alice)
        ).json()["items"]
        alice_member_id = next(m["id"] for m in members if m["email"] == "alice@example.test")
        assert (
            await client.delete(
                f"/api/v1/workspaces/{ws_id}/members/{alice_member_id}",
                headers=hdr_alice,
            )
        ).status_code == 409
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}/members/{alice_member_id}",
                headers=hdr_alice,
                json={"role_name": "viewer"},
            )
        ).status_code == 409

        # Admin updates Bob's role, rejects unknown role, updates workspace.
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}/members/{bob_member_id}",
                headers=hdr_alice,
                json={"role_name": "operator"},
            )
        ).status_code == 200
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}/members/{bob_member_id}",
                headers=hdr_alice,
                json={"role_name": "super_hacker"},
            )
        ).status_code == 400
        assert (
            await client.patch(
                f"/api/v1/workspaces/{ws_id}",
                headers=hdr_alice,
                json={"name": "Alpha WS Updated"},
            )
        ).status_code == 200

        # 5. Project CRUD + authorization (Bob is operator: can read, cannot delete).
        proj = await client.post(
            f"/api/v1/workspaces/{ws_id}/projects",
            headers=hdr_alice,
            json={"slug": "checkout-api", "name": "Checkout API"},
        )
        assert proj.status_code == 201
        proj_id = proj.json()["id"]
        assert (await client.get(f"/api/v1/projects/{proj_id}", headers=hdr_bob)).status_code == 200
        assert (
            await client.delete(f"/api/v1/projects/{proj_id}", headers=hdr_bob)
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/projects/{proj_id}",
                headers=hdr_alice,
                json={"name": "Checkout v2", "environment": "staging", "default_config": {"k": 1}},
            )
        ).status_code == 200
        assert (
            await client.delete(f"/api/v1/projects/{proj_id}", headers=hdr_alice)
        ).status_code == 204

        # Removing Bob immediately revokes project access (404 masked).
        assert (
            await client.delete(
                f"/api/v1/workspaces/{ws_id}/members/{bob_member_id}",
                headers=hdr_alice,
            )
        ).status_code == 204
        assert (await client.get(f"/api/v1/projects/{proj_id}", headers=hdr_bob)).status_code == 404

        # Archiving workspace preserves record and hides it from active reads.
        assert (
            await client.delete(f"/api/v1/workspaces/{ws_id}", headers=hdr_alice)
        ).status_code == 204
        assert (
            await client.patch(f"/api/v1/workspaces/{ws_id}", headers=hdr_alice, json={"name": "X"})
        ).status_code == 404

        # 6. Password reset request/confirm/replay + session revocation.
        reset_req = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"email": "alice@example.test"},
        )
        assert reset_req.status_code == 200
        # Unknown email returns identical message (no enumeration).
        unknown_req = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"email": "nobody@example.test"},
        )
        assert unknown_req.json() == reset_req.json()
        assert len(notifier.sent) == 1
        reset_token = notifier.sent[0][1]

        confirm = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": reset_token, "new_password": "NewAlicePassword456!"},
        )
        assert confirm.status_code == 200
        # Replay fails.
        replay_reset = await client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"token": reset_token, "new_password": "AnotherPassword789!"},
        )
        assert replay_reset.status_code == 401
        # Previous session was revoked.
        assert (await client.get("/api/v1/auth/me", headers=hdr_alice)).status_code == 401

        # Logout clears cookie.
        logout = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "https://app.example.test"},
        )
        assert logout.status_code == 204
        # Ensure audit records never contain plaintext passwords or reset tokens.
        audit_blob = str([a.event_metadata for a in store.audits])
        assert "AlicePassword123!" not in audit_blob
        assert reset_token not in audit_blob
        assert len(store.audits) >= 8
