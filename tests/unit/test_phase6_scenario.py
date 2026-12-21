"""Controlled fixture-based end-to-end Phase 6 operational scenario test."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.app import create_app
from ev_masre_core.auth.tokens import create_access_token
from ev_masre_core.cache import RedisManager
from ev_masre_core.config import Environment, Settings
from ev_masre_core.incidents.detection import DetectionRule
from ev_masre_core.incidents.evidence import EvidenceService
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.observability.normalization import NormalizedObservation
from ev_masre_core.persistence import PostgresManager
from ev_masre_core.persistence.enums import MembershipStatus
from ev_masre_core.persistence.models.identity import (
    Project,
    Role,
    User,
    UserSession,
    WorkspaceMember,
)
from ev_masre_core.persistence.models.incidents import (
    EvidenceBundle,
    EvidenceBundleItem,
    EvidenceRecord,
    Incident,
    IncidentEvent,
)
from ev_masre_core.persistence.models.integrations import (
    Integration,
    IntegrationCredential,
    WatchCheckpoint,
    WatchEvent,
    WatchSession,
)
from ev_masre_core.persistence.models.workflow import AuditEvent, IdempotencyKey, OutboxEvent
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.telemetry.webhooks import compute_webhook_signature
from ev_masre_core.watches.runner import MonitoringRunner

_ENC_KEY = base64.urlsafe_b64encode(b"7" * 32).decode("ascii")


class _Store:
    def __init__(self) -> None:
        self.users: dict[UUID, User] = {}
        self.roles: dict[UUID, Role] = {}
        self.sessions: dict[UUID, UserSession] = {}
        self.members: dict[UUID, WorkspaceMember] = {}
        self.projects: dict[UUID, Project] = {}
        self.integrations: dict[UUID, Integration] = {}
        self.credentials: list[IntegrationCredential] = []
        self.watches: dict[UUID, WatchSession] = {}
        self.checkpoints: dict[UUID, WatchCheckpoint] = {}
        self.watch_events: list[WatchEvent] = []
        self.incidents: dict[UUID, Incident] = {}
        self.incident_events: list[IncidentEvent] = []
        self.evidence: list[EvidenceRecord] = []
        self.bundles: list[EvidenceBundle] = []
        self.bundle_items: list[EvidenceBundleItem] = []
        self.outbox: list[OutboxEvent] = []
        self.idempotency: dict[str, IdempotencyKey] = {}
        self.audits: list[AuditEvent] = []


class _FakeSession:
    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _patch_uow(monkeypatch: Any, store: _Store) -> None:
    from ev_masre_core.persistence.repositories import base as rb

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

    class _Projects:
        async def get_by_id(self, *, workspace_id: UUID, project_id: UUID) -> Project | None:
            p = store.projects.get(project_id)
            return p if p and p.workspace_id == workspace_id else None

    class _Integrations:
        async def get_by_id_unchecked(self, iid: UUID) -> Integration | None:
            return store.integrations.get(iid)

        async def get_by_id(
            self, *, workspace_id: UUID, integration_id: UUID
        ) -> Integration | None:
            i = store.integrations.get(integration_id)
            return i if i and i.workspace_id == workspace_id else None

    class _Creds:
        async def get_latest(
            self, *, workspace_id: UUID, integration_id: UUID
        ) -> IntegrationCredential | None:
            ms = [
                c
                for c in store.credentials
                if c.workspace_id == workspace_id and c.integration_id == integration_id
            ]
            return ms[-1] if ms else None

    class _Watches:
        async def add(self, w: WatchSession) -> WatchSession:
            now = datetime.now(tz=UTC)
            w.created_at = now
            w.updated_at = now
            store.watches[w.id] = w
            return w

        async def get_by_id_unchecked(self, wid: UUID) -> WatchSession | None:
            return store.watches.get(wid)

        async def list_by_workspace(
            self, *, workspace_id: UUID, **_kw: Any
        ) -> rb.Page[WatchSession]:
            rows = [w for w in store.watches.values() if w.workspace_id == workspace_id]
            return rb.Page(items=rows, limit=50, offset=0, has_more=False)

        async def get_checkpoint(
            self, *, workspace_id: UUID, watch_session_id: UUID
        ) -> WatchCheckpoint | None:
            cp = store.checkpoints.get(watch_session_id)
            return cp if cp and cp.workspace_id == workspace_id else None

        async def add_checkpoint(self, cp: WatchCheckpoint) -> WatchCheckpoint:
            store.checkpoints[cp.watch_session_id] = cp
            return cp

        async def append_event(self, ev: WatchEvent) -> WatchEvent:
            ev.id = ev.id or uuid4()
            store.watch_events.append(ev)
            return ev

        async def list_events(
            self, *, workspace_id: UUID, watch_session_id: UUID, **_kw: Any
        ) -> rb.Page[WatchEvent]:
            rows = [
                e
                for e in store.watch_events
                if e.workspace_id == workspace_id and e.watch_session_id == watch_session_id
            ]
            return rb.Page(items=rows, limit=50, offset=0, has_more=False)

    class _Incidents:
        async def add(self, inc: Incident) -> Incident:
            now = datetime.now(tz=UTC)
            inc.created_at = now
            inc.updated_at = now
            store.incidents[inc.id] = inc
            return inc

        async def get_by_id_unchecked(self, iid: UUID) -> Incident | None:
            return store.incidents.get(iid)

        async def get_active_by_dedup_key(
            self, *, workspace_id: UUID, project_id: UUID, dedup_key: str
        ) -> Incident | None:
            return next(
                (
                    i
                    for i in store.incidents.values()
                    if i.workspace_id == workspace_id
                    and i.project_id == project_id
                    and i.dedup_key == dedup_key
                    and i.status != "resolved"
                ),
                None,
            )

        async def list_by_workspace(self, *, workspace_id: UUID, **_kw: Any) -> rb.Page[Incident]:
            rows = [i for i in store.incidents.values() if i.workspace_id == workspace_id]
            return rb.Page(items=rows, limit=50, offset=0, has_more=False)

        async def append_event(self, ev: IncidentEvent) -> IncidentEvent:
            ev.id = ev.id or uuid4()
            store.incident_events.append(ev)
            return ev

        async def list_events(
            self, *, workspace_id: UUID, incident_id: UUID, **_kw: Any
        ) -> rb.Page[IncidentEvent]:
            rows = [
                e
                for e in store.incident_events
                if e.workspace_id == workspace_id and e.incident_id == incident_id
            ]
            return rb.Page(items=rows, limit=50, offset=0, has_more=False)

    class _Evidence:
        async def add_record(self, r: EvidenceRecord) -> EvidenceRecord:
            r.created_at = datetime.now(tz=UTC)
            store.evidence.append(r)
            return r

        async def add_bundle(self, b: EvidenceBundle) -> EvidenceBundle:
            store.bundles.append(b)
            return b

        async def add_bundle_item(self, item: EvidenceBundleItem) -> EvidenceBundleItem:
            store.bundle_items.append(item)
            return item

        async def list_by_incident(
            self, *, workspace_id: UUID, incident_id: UUID, **_kw: Any
        ) -> rb.Page[EvidenceRecord]:
            rows = [
                e
                for e in store.evidence
                if e.workspace_id == workspace_id and e.incident_id == incident_id
            ]
            return rb.Page(items=rows, limit=50, offset=0, has_more=False)

    class _Outbox:
        async def add(self, o: OutboxEvent) -> OutboxEvent:
            store.outbox.append(o)
            return o

    class _Idemp:
        async def get_by_scope_key(self, key: str) -> IdempotencyKey | None:
            return store.idempotency.get(key)

        async def add(self, row: IdempotencyKey) -> IdempotencyKey:
            store.idempotency[row.scope_key] = row
            return row

    class _Audits:
        async def append(self, e: AuditEvent) -> AuditEvent:
            store.audits.append(e)
            return e

    def _init(self: UnitOfWork, session: Any) -> None:
        self.session = session
        self.users = _Users()  # type: ignore[assignment]
        self.sessions = _Sessions()  # type: ignore[assignment]
        self.workspace_members = _Members()  # type: ignore[assignment]
        self.projects = _Projects()  # type: ignore[assignment]
        self.integrations = _Integrations()  # type: ignore[assignment]
        self.integration_credentials = _Creds()  # type: ignore[assignment]
        self.watches = _Watches()  # type: ignore[assignment]
        self.incidents = _Incidents()  # type: ignore[assignment]
        self.evidence = _Evidence()  # type: ignore[assignment]
        self.outbox = _Outbox()  # type: ignore[assignment]
        self.idempotency = _Idemp()  # type: ignore[assignment]
        self.audit = _Audits()  # type: ignore[assignment]

    monkeypatch.setattr(UnitOfWork, "__init__", _init)


async def test_controlled_operational_scenario_fixture_e2e(monkeypatch: Any) -> None:
    store = _Store()
    _patch_uow(monkeypatch, store)
    ws_a, ws_b, proj_a, integ_id = uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime.now(tz=UTC)

    admin_role = Role(id=uuid4(), name="admin", is_system=True)
    store.roles[admin_role.id] = admin_role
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
        role_id=admin_role.id,
        status=MembershipStatus.ACTIVE.value,
    )
    store.projects[proj_a] = Project(
        id=proj_a, workspace_id=ws_a, slug="checkout", name="Checkout", environment="test"
    )
    store.integrations[integ_id] = Integration(
        id=integ_id,
        workspace_id=ws_a,
        project_id=proj_a,
        provider_type="prometheus",
        name="Prom",
        endpoint_url="https://prom.example.com",
        is_enabled=True,
        permissions_scope={"read": ["metrics:read"]},
        scoped_resources={"services": ["checkout-api"]},
        config={},
    )
    cipher = CredentialCipher(active_key_version="v1", keys_b64={"v1": _ENC_KEY})
    blob = cipher.encrypt(
        workspace_id=ws_a,
        integration_id=integ_id,
        credential_payload={"webhook_secret": "synthetic-webhook-secret"},
    )
    store.credentials.append(
        IntegrationCredential(
            id=uuid4(),
            workspace_id=ws_a,
            integration_id=integ_id,
            credential_ref="ref:wh",
            key_version=blob.key_version,
            ciphertext=blob.ciphertext,
            nonce=blob.nonce,
            aad_hash=blob.aad_hash,
        )
    )

    settings = Settings(
        environment=Environment.TEST,
        jwt_signing_key=SecretStr("p6-test-strong-secret-key-at-least-32-bytes!!"),
        credential_encryption_key=SecretStr(_ENC_KEY),
    )
    app = create_app(
        settings,
        postgres_manager=PostgresManager(settings),
        redis_manager=RedisManager(settings),
        configure_app_logging=False,
    )

    async def _override_session() -> AsyncIterator[Any]:
        yield _FakeSession()

    app.dependency_overrides[get_db_session] = _override_session
    tok_a, _ = create_access_token(settings, user_id=alice.id, session_id=sess_a.id)
    tok_b, _ = create_access_token(settings, user_id=bob.id, session_id=sess_b.id)
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Create watch, start (idempotent), verify honest worker state.
        w_resp = await client.post(
            "/api/v1/watches",
            headers=hdr_a,
            json={
                "workspace_id": str(ws_a),
                "project_id": str(proj_a),
                "integration_id": str(integ_id),
                "service_name": "checkout-api",
                "poll_interval_sec": 60,
            },
        )
        assert w_resp.status_code == 201
        watch_id = UUID(w_resp.json()["id"])
        assert (
            await client.post(f"/api/v1/watches/{watch_id}/start", headers=hdr_a)
        ).status_code == 200
        assert (await client.get(f"/api/v1/watches/{watch_id}/status", headers=hdr_a)).json()[
            "worker_execution_state"
        ] == "not_started_phase6"
        assert (await client.get(f"/api/v1/watches/{watch_id}", headers=hdr_b)).status_code == 404

        # 2. Controlled single monitoring iteration detects threshold breach & advances checkpoint.
        runner = MonitoringRunner()
        obs = [
            NormalizedObservation(
                observation_type="metric",
                source_provider="prometheus",
                integration_id=integ_id,
                workspace_id=ws_a,
                project_id=proj_a,
                service="checkout-api",
                observed_at=now,
                source_ref="prom:latency_ms",
                metric_name="latency_ms",
                metric_value=1450.0,
            )
        ]

        async def _fake_collect(
            _w: WatchSession, _s: datetime, _e: datetime
        ) -> list[NormalizedObservation]:
            return obs

        rule = DetectionRule(
            rule_id="latency-high", metric_name="latency_ms", operator="gt", threshold=500.0
        )
        uow = UnitOfWork(_FakeSession())  # type: ignore[arg-type]
        iteration = await runner.run_once(
            uow, watch=store.watches[watch_id], collector=_fake_collect, rules=[rule], now=now
        )
        assert iteration.outcome == "completed"
        assert len(iteration.breached_rules) == 1
        assert store.checkpoints[watch_id].last_success_at == now

        # 3. Signed webhook creates incident + timeline + pending outbox; unsigned rejected.
        event_payload = {
            "integration_id": str(integ_id),
            "delivery_id": "deliv-001",
            "event_type": "alert.firing",
            "service_name": "checkout-api",
            "severity": "high",
            "fingerprint": "checkout-latency-high",
            "summary": "Latency exceeded 500ms",
            "observed_at": now.isoformat(),
        }
        raw = json.dumps(event_payload).encode("utf-8")
        ts = str(int(now.timestamp()))
        assert (
            await client.post(
                "/api/v1/telemetry/events",
                content=raw,
                headers={"Content-Type": "application/json"},
            )
        ).status_code == 401

        sig = compute_webhook_signature("synthetic-webhook-secret", ts, raw)
        ev_resp = await client.post(
            "/api/v1/telemetry/events",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-EV-Signature": sig,
                "X-EV-Timestamp": ts,
            },
        )
        assert ev_resp.status_code == 202
        assert ev_resp.json()["duplicate"] is False
        inc_id = UUID(ev_resp.json()["incident_id"])
        assert len(store.outbox) == 1
        assert store.outbox[0].status == "pending"

        # Duplicate delivery prevented!
        dup_resp = await client.post(
            "/api/v1/telemetry/events",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-EV-Signature": sig,
                "X-EV-Timestamp": ts,
            },
        )
        assert dup_resp.status_code == 202
        assert dup_resp.json()["duplicate"] is True
        assert len(store.incidents) == 1

        # 4. Collect evidence + bundle, retrieve timeline/evidence, verify lifecycle & isolation.
        await EvidenceService().create_bundle_from_observations(
            uow, incident=store.incidents[inc_id], observations=obs
        )
        assert len(store.evidence) == 1
        assert len(store.bundles) == 1

        assert (
            len(
                (await client.get(f"/api/v1/incidents/{inc_id}/evidence", headers=hdr_a)).json()[
                    "items"
                ]
            )
            == 1
        )
        assert (
            len(
                (await client.get(f"/api/v1/incidents/{inc_id}/timeline", headers=hdr_a)).json()[
                    "items"
                ]
            )
            >= 2
        )
        assert (await client.get(f"/api/v1/incidents/{inc_id}", headers=hdr_b)).status_code == 404

        assert (
            await client.post(
                f"/api/v1/incidents/{inc_id}/acknowledge", headers=hdr_a, json={"reason": "On it"}
            )
        ).status_code == 200
        assert (
            await client.post(
                f"/api/v1/incidents/{inc_id}/close", headers=hdr_a, json={"reason": "Mitigated"}
            )
        ).status_code == 200
        assert (
            await client.post(
                f"/api/v1/incidents/{inc_id}/reopen", headers=hdr_a, json={"reason": "Regressed"}
            )
        ).status_code == 200

        # Honest alerts & health responses (no fabricated healthy data).
        alerts_resp = await client.get(
            "/api/v1/telemetry/alerts",
            params={
                "integration_id": str(integ_id),
                "service": "checkout-api",
                "start": now.isoformat(),
                "end": (now.replace(second=min(now.second + 1, 59))).isoformat(),
            },
            headers=hdr_a,
        )
        assert alerts_resp.status_code in {200, 400}
        health_resp = await client.get(
            "/api/v1/telemetry/services/checkout-api/health", headers=hdr_a
        )
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "unknown"

        # Stop watch cleanly & verify watch list/events/patch + runner failure & skipped_stopped.
        assert (
            await client.get(f"/api/v1/watches?workspace_id={ws_a}", headers=hdr_a)
        ).status_code == 200
        assert (await client.get(f"/api/v1/watches/{watch_id}", headers=hdr_a)).status_code == 200

        async def _failing_collect(
            _w: WatchSession, _s: datetime, _e: datetime
        ) -> list[NormalizedObservation]:
            raise RuntimeError("collector boom")

        prev_success = store.checkpoints[watch_id].last_success_at
        failed_iter = await runner.run_once(
            uow, watch=store.watches[watch_id], collector=_failing_collect, rules=[rule], now=now
        )
        assert failed_iter.outcome == "failed"
        assert store.checkpoints[watch_id].last_success_at == prev_success
        assert store.checkpoints[watch_id].consecutive_failures == 1

        # Manual incident create, list, metadata update.
        manual_inc = await client.post(
            "/api/v1/incidents",
            headers=hdr_a,
            json={
                "workspace_id": str(ws_a),
                "project_id": str(proj_a),
                "title": "Manual SRE finding",
                "symptom_summary": "Manual test symptom",
                "severity": "medium",
                "service_names": ["checkout-api"],
                "fingerprint": "manual-fp-1",
            },
        )
        assert manual_inc.status_code == 201
        manual_id = manual_inc.json()["id"]
        assert (
            await client.get(f"/api/v1/incidents?workspace_id={ws_a}", headers=hdr_a)
        ).status_code == 200
        assert (
            await client.patch(
                f"/api/v1/incidents/{manual_id}",
                headers=hdr_a,
                json={"title": "Manual SRE finding updated", "severity": "high"},
            )
        ).status_code == 200

        assert (
            await client.post(f"/api/v1/watches/{watch_id}/stop", headers=hdr_a)
        ).status_code == 200
        assert (
            await client.get(f"/api/v1/watches/{watch_id}/events", headers=hdr_a)
        ).status_code == 200
        assert (
            await client.patch(
                f"/api/v1/watches/{watch_id}", headers=hdr_a, json={"poll_interval_sec": 120}
            )
        ).status_code == 200
        stopped_iter = await runner.run_once(
            uow, watch=store.watches[watch_id], collector=_fake_collect, rules=[rule], now=now
        )
        assert stopped_iter.outcome == "skipped_stopped"

        # Telemetry metrics & logs service coverage via MockTransport.
        import httpx

        from ev_masre_core.telemetry.service import TelemetryService

        prom_svc = TelemetryService(
            settings=settings,
            cipher=cipher,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "data": {
                            "result": [
                                {
                                    "metric": {"service": "checkout-api"},
                                    "values": [[now.timestamp(), "42.0"]],
                                }
                            ]
                        },
                    },
                )
            ),
        )
        m_resp = await prom_svc.query_metrics(
            uow,
            integration=store.integrations[integ_id],
            metric_name="latency_ms",
            service="checkout-api",
            start=now.replace(microsecond=0),
            end=(now.replace(microsecond=0)).replace(minute=min(now.minute + 1, 59)),
        )
        assert m_resp.availability.value in {"available", "empty"}

        loki_integ = Integration(
            id=uuid4(),
            workspace_id=ws_a,
            project_id=proj_a,
            provider_type="loki",
            name="Loki",
            endpoint_url="https://loki.example.com",
            is_enabled=True,
            permissions_scope={"read": ["logs:read"]},
            scoped_resources={"services": ["checkout-api"]},
            config={},
        )
        loki_svc = TelemetryService(
            settings=settings,
            cipher=cipher,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "data": {
                            "result": [
                                {
                                    "stream": {"service": "checkout-api", "level": "info"},
                                    "values": [[str(int(now.timestamp() * 1_000_000_000)), "ok"]],
                                }
                            ]
                        },
                    },
                )
            ),
        )
        l_resp = await loki_svc.query_logs(
            uow,
            integration=loki_integ,
            service="checkout-api",
            start=now.replace(microsecond=0),
            end=(now.replace(microsecond=0)).replace(minute=min(now.minute + 1, 59)),
        )
        assert l_resp.availability.value in {"available", "empty"}
