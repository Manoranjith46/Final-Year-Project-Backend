"""Unit tests for Phase 7 outbox dispatcher, scheduler, recovery, worker, and WebSocket."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from tests.unit.test_phase7_core import FakeRedisStreams

from ev_masre_core.app import create_app
from ev_masre_core.auth.tokens import create_access_token
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.persistence.enums import JobStatus, OutboxStatus, WatchStatus
from ev_masre_core.persistence.models.integrations import WatchCheckpoint, WatchSession
from ev_masre_core.persistence.models.workflow import JobRecord, OutboxEvent
from ev_masre_core.workflows.contracts import (
    FailureCategory,
    JobMessageEnvelope,
    JobType,
)
from ev_masre_core.workflows.handlers import (
    JobContext,
    JobExecutionError,
    JobOutcome,
    build_default_registry,
)
from ev_masre_core.workflows.outbox import OutboxDispatcher
from ev_masre_core.workflows.recovery import RecoveryCoordinator
from ev_masre_core.workflows.scheduler import WatchScheduler, is_watch_due
from ev_masre_core.workflows.streams import RedisStreamsTransport, StreamEntry
from ev_masre_core.workflows.worker import AsyncWorker


class _ScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> _ScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None


class _FakeAsyncSession:
    """Minimal in-memory session supporting Phase 7 unit tests without PostgreSQL."""

    def __init__(self, store: dict[tuple[type[Any], Any], Any]) -> None:
        self._store = store
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> _FakeAsyncSession:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()
        self._store[(type(obj), obj.id)] = obj

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True

    async def get(self, model: type[Any], pk: Any) -> Any:
        return self._store.get((model, pk))

    async def execute(self, _stmt: Any) -> _ScalarResult:
        return _ScalarResult([])


class _FakeSessionFactory:
    def __init__(self, store: dict[tuple[type[Any], Any], Any]) -> None:
        self.store = store
        self.sessions: list[_FakeAsyncSession] = []

    def __call__(self) -> _FakeAsyncSession:
        sess = _FakeAsyncSession(self.store)
        self.sessions.append(sess)
        return sess


def _make_outbox_row(*, event_type: str = "monitoring.iteration") -> OutboxEvent:
    now = datetime.now(tz=UTC)
    return OutboxEvent(
        id=uuid4(),
        workspace_id=uuid4(),
        stream_name="ev:test:jobs",
        event_type=event_type,
        schema_version="1.0",
        aggregate_type="watch_session",
        aggregate_id=uuid4(),
        payload={"project_id": str(uuid4())},
        correlation_id="corr-outbox-1",
        status=OutboxStatus.PENDING.value,
        attempts=0,
        available_at=now - timedelta(seconds=5),
    )


def _make_job(*, status: str = JobStatus.QUEUED.value, max_attempts: int = 3) -> JobRecord:
    return JobRecord(
        id=uuid4(),
        workspace_id=uuid4(),
        job_type=JobType.MONITORING_ITERATION.value,
        correlation_id="corr-job-1",
        status=status,
        attempts=0,
        max_attempts=max_attempts,
        updated_at=datetime.now(tz=UTC) - timedelta(minutes=10),
    )


async def test_outbox_dispatcher_success_failure_and_stranded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store: dict[tuple[type[Any], Any], Any] = {}
    factory = _FakeSessionFactory(store)
    fake_redis = FakeRedisStreams()
    transport = RedisStreamsTransport(fake_redis)
    dispatcher = OutboxDispatcher(
        session_factory=factory,  # type: ignore[arg-type]
        transport=transport,
        environment="test",
        max_attempts=2,
    )

    row = _make_outbox_row()
    store[(OutboxEvent, row.id)] = row

    async def _claim_batch(self: Any, *, now: datetime, limit: int = 20) -> list[OutboxEvent]:
        return [
            r
            for (cls, _), r in list(store.items())
            if cls is OutboxEvent
            and r.status == OutboxStatus.PENDING.value
            and r.available_at <= now
        ]

    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.workflow.OutboxRepository.claim_pending_batch",
        _claim_batch,
    )

    res = await dispatcher.dispatch_once()
    assert res.claimed == 1
    assert res.published == 1
    assert res.failed == 0
    assert row.status == OutboxStatus.PUBLISHED.value
    assert row.published_at is not None

    # Redis failure schedules retry then marks failed at max_attempts.
    row2 = _make_outbox_row()
    store[(OutboxEvent, row2.id)] = row2
    fake_redis.raise_on_xadd = RuntimeError("redis down")
    res_fail = await dispatcher.dispatch_once()
    assert res_fail.failed == 1
    assert row2.status == OutboxStatus.PENDING.value
    assert row2.error_category == FailureCategory.TRANSIENT_REDIS.value

    row2.available_at = datetime.now(tz=UTC) - timedelta(seconds=1)
    res_fail2 = await dispatcher.dispatch_once()
    assert res_fail2.failed == 1
    assert row2.status == OutboxStatus.FAILED.value

    # Stranded job reconciliation re-publishes queued stale jobs.
    fake_redis.raise_on_xadd = None
    stranded = _make_job(status=JobStatus.QUEUED.value)
    store[(JobRecord, stranded.id)] = stranded

    async def _exec_stranded(self: Any, _stmt: Any) -> _ScalarResult:
        return _ScalarResult([stranded])

    monkeypatch.setattr(_FakeAsyncSession, "execute", _exec_stranded)
    repub = await dispatcher.reconcile_stranded_jobs(stale_after_seconds=60)
    assert repub == 1
    assert stranded.stream_message_id is not None


async def test_watch_scheduler_due_and_in_flight(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(tz=UTC)
    assert is_watch_due(poll_interval_sec=30, last_success_at=None, now=now) is True
    assert (
        is_watch_due(poll_interval_sec=30, last_success_at=now - timedelta(seconds=10), now=now)
        is False
    )
    assert (
        is_watch_due(poll_interval_sec=30, last_success_at=now - timedelta(seconds=45), now=now)
        is True
    )

    store: dict[tuple[type[Any], Any], Any] = {}
    factory = _FakeSessionFactory(store)
    w_due = WatchSession(
        id=uuid4(),
        workspace_id=uuid4(),
        project_id=uuid4(),
        integration_id=uuid4(),
        service_name="svc-a",
        status=WatchStatus.ACTIVE.value,
        poll_interval_sec=30,
    )
    w_not_due = WatchSession(
        id=uuid4(),
        workspace_id=uuid4(),
        project_id=uuid4(),
        integration_id=uuid4(),
        service_name="svc-b",
        status=WatchStatus.ACTIVE.value,
        poll_interval_sec=300,
    )
    cp_not_due = WatchCheckpoint(
        id=uuid4(),
        workspace_id=w_not_due.workspace_id,
        watch_session_id=w_not_due.id,
        last_seen_at=now - timedelta(seconds=5),
        consecutive_failures=0,
    )

    call_n = {"n": 0}

    async def _exec_sched(self: Any, _stmt: Any) -> _ScalarResult:
        call_n["n"] += 1
        if call_n["n"] == 1:
            return _ScalarResult([w_due, w_not_due])
        if call_n["n"] in {2, 3}:
            return _ScalarResult([])  # no checkpoint and no in-flight job for w_due
        return _ScalarResult([cp_not_due])

    monkeypatch.setattr(_FakeAsyncSession, "execute", _exec_sched)

    scheduler = WatchScheduler(
        session_factory=factory,  # type: ignore[arg-type]
        environment="test",
    )
    result = await scheduler.schedule_due_watches(now=now)
    assert result.inspected == 2
    assert result.scheduled == 1
    assert result.skipped_not_due == 1


async def test_recovery_coordinator_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(tz=UTC)
    store: dict[tuple[type[Any], Any], Any] = {}
    factory = _FakeSessionFactory(store)
    fake_redis = FakeRedisStreams()
    transport = RedisStreamsTransport(fake_redis)

    j_requeue = _make_job(status=JobStatus.RUNNING.value, max_attempts=3)
    j_requeue.attempts = 1
    j_requeue.locked_by = "dead-worker"
    j_requeue.locked_until = now - timedelta(seconds=30)

    j_dlq = _make_job(status=JobStatus.RUNNING.value, max_attempts=2)
    j_dlq.attempts = 2
    j_dlq.locked_by = "dead-worker"
    j_dlq.locked_until = now - timedelta(seconds=30)

    async def _exec_rec(self: Any, _stmt: Any) -> _ScalarResult:
        return _ScalarResult([j_requeue, j_dlq])

    monkeypatch.setattr(_FakeAsyncSession, "execute", _exec_rec)

    env = JobMessageEnvelope(
        job_id=j_requeue.id, job_type="monitoring.iteration", correlation_id="c"
    )
    await transport.publish(stream_name="ev:test:jobs", envelope=env)
    await fake_redis.xadd("ev:test:jobs", {"schema_version": "bad", "envelope": "{}"})

    coord = RecoveryCoordinator(
        session_factory=factory,  # type: ignore[arg-type]
        transport=transport,
        stream_name="ev:test:jobs",
        group_name="g1",
        consumer_name="recover-1",
    )
    summary = await coord.run_sweep(now=now)
    assert summary.expired_leases_requeued == 1
    assert summary.expired_leases_dlq == 1
    assert summary.reclaimed_stream_entries == 1
    assert summary.malformed_stream_entries == 1
    assert j_requeue.status == JobStatus.QUEUED.value
    assert j_dlq.status == JobStatus.DLQ.value


async def test_worker_lifecycle_ack_ordering_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    store: dict[tuple[type[Any], Any], Any] = {}
    factory = _FakeSessionFactory(store)
    fake_redis = FakeRedisStreams()
    transport = RedisStreamsTransport(fake_redis)

    async def _get_by_id(self: Any, job_id: Any) -> Any:
        return store.get((JobRecord, job_id))

    async def _claim_lease(
        self: Any, *, job_id: Any, worker_id: str, now: datetime, locked_until: datetime
    ) -> bool:
        job = store.get((JobRecord, job_id))
        if job is None or job.status not in {JobStatus.QUEUED.value, JobStatus.RETRYING.value}:
            return False
        job.status = JobStatus.RUNNING.value
        job.locked_by = worker_id
        job.locked_until = locked_until
        job.attempts += 1
        return True

    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.workflow.JobRepository.get_by_id",
        _get_by_id,
    )
    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.workflow.JobRepository.claim_job_lease",
        _claim_lease,
    )

    async def ok_handler(_session: Any, _ctx: JobContext) -> JobOutcome:
        return JobOutcome(status="succeeded", checkpoint={"step": "done"})

    async def retry_handler(_session: Any, _ctx: JobContext) -> JobOutcome:
        raise JobExecutionError("temp down", category=FailureCategory.TRANSIENT_CONNECTOR)

    async def timeout_handler(_session: Any, _ctx: JobContext) -> JobOutcome:
        await asyncio.sleep(2.0)
        return JobOutcome(status="succeeded")

    async def boom_handler(_session: Any, _ctx: JobContext) -> JobOutcome:
        raise RuntimeError("unexpected")

    reg = build_default_registry(
        monitoring_handler=ok_handler,
        event_process_handler=retry_handler,
        evidence_collect_handler=timeout_handler,
        watch_activate_handler=boom_handler,
    )
    worker = AsyncWorker(
        session_factory=factory,  # type: ignore[arg-type]
        transport=transport,
        registry=reg,
        stream_name="ev:test:jobs",
        group_name="g1",
        consumer_id="worker-1",
        job_timeout_seconds=1.0,
    )

    def _entry(job: JobRecord, jtype: str, mid: str) -> StreamEntry:
        return StreamEntry(
            stream_name="ev:test:jobs",
            message_id=mid,
            envelope=JobMessageEnvelope(job_id=job.id, job_type=jtype, correlation_id="c"),
        )

    # 1. Success + ack.
    j_ok = _make_job()
    store[(JobRecord, j_ok.id)] = j_ok
    assert (
        await worker.process_entry(_entry(j_ok, JobType.MONITORING_ITERATION.value, "1-0")) is True
    )
    assert j_ok.status == JobStatus.SUCCEEDED.value
    assert j_ok.checkpoint == {"step": "done"}

    # 2. Duplicate terminal message is skipped and acked.
    assert (
        await worker.process_entry(_entry(j_ok, JobType.MONITORING_ITERATION.value, "2-0")) is True
    )
    assert worker.metrics.duplicates_skipped == 1

    # 3. Missing DB job is NOT acked.
    j_missing = _make_job()
    assert (
        await worker.process_entry(_entry(j_missing, JobType.MONITORING_ITERATION.value, "3-0"))
        is False
    )

    # 4. Unsupported job type -> DLQ + ack.
    j_bad = _make_job()
    store[(JobRecord, j_bad.id)] = j_bad
    assert await worker.process_entry(_entry(j_bad, "unknown.job", "4-0")) is True
    assert j_bad.status == JobStatus.DLQ.value
    assert j_bad.error_category == FailureCategory.UNSUPPORTED_JOB_TYPE.value

    # 5. Retryable error -> retrying + ack.
    j_retry = _make_job(max_attempts=3)
    store[(JobRecord, j_retry.id)] = j_retry
    assert await worker.process_entry(_entry(j_retry, JobType.EVENT_PROCESS.value, "5-0")) is True
    assert j_retry.status == JobStatus.RETRYING.value

    # 6. Unexpected error -> DLQ + ack.
    j_boom = _make_job(max_attempts=3)
    store[(JobRecord, j_boom.id)] = j_boom
    assert await worker.process_entry(_entry(j_boom, JobType.WATCH_ACTIVATE.value, "6-0")) is True
    assert j_boom.status == JobStatus.DLQ.value

    # 7. Deferred AI investigation stays queued.
    j_ai = _make_job()
    store[(JobRecord, j_ai.id)] = j_ai
    assert (
        await worker.process_entry(_entry(j_ai, JobType.AI_INVESTIGATION_PENDING.value, "7-0"))
        is True
    )
    assert j_ai.status == JobStatus.QUEUED.value
    assert j_ai.last_error == "ai_investigation_deferred_to_phase_8"

    # 8. Timeout -> retrying + ack.
    j_to = _make_job(max_attempts=3)
    store[(JobRecord, j_to.id)] = j_to
    assert await worker.process_entry(_entry(j_to, JobType.EVIDENCE_COLLECT.value, "8-0")) is True
    assert j_to.status == JobStatus.RETRYING.value

    # 9. Poll once handles malformed + valid messages and request_shutdown stops run_forever.
    await fake_redis.xadd("ev:test:jobs", {"schema_version": "9.9", "envelope": "{}"})
    assert await worker.poll_once() == 0
    worker.request_shutdown()
    await worker.run_forever()
    assert worker.running is False


def test_websocket_auth_origin_and_workspace_scoping(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        environment=Environment.TEST,
        cors_allowed_origins=["http://localhost:3000"],
        csrf_enforce_origin=True,
        jwt_signing_key="test-only-signing-key-min-32-chars!!",
    )
    pg_mgr = MagicMock()
    pg_mgr.initialize = MagicMock()
    pg_mgr.dispose = AsyncMock()
    redis_mgr = MagicMock()
    redis_mgr.initialize = MagicMock()
    redis_mgr.close = AsyncMock()
    redis_mgr.is_initialized = False

    ws_id = uuid4()
    user_id = uuid4()
    token, _ = create_access_token(settings, user_id=user_id, session_id=uuid4())

    app = create_app(
        settings=settings,
        postgres_manager=pg_mgr,
        redis_manager=redis_mgr,
        configure_app_logging=False,
    )

    store: dict[tuple[type[Any], Any], Any] = {}
    pg_mgr.session_factory = _FakeSessionFactory(store)

    allowed_member = {"allow": False}

    async def _get_active(self: Any, *, workspace_id: Any, user_id: Any) -> Any:
        if allowed_member["allow"] and workspace_id == ws_id:
            return (SimpleNamespace(status="active"), SimpleNamespace(name="member"))
        return None

    monkeypatch.setattr(
        "ev_masre_core.persistence.repositories.identity.WorkspaceMemberRepository.get_active_membership",
        _get_active,
    )

    with TestClient(app) as client:
        # Disallowed Origin rejected.
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                f"/api/v1/ws?workspace_id={ws_id}",
                headers={"origin": "https://evil.example"},
            ),
        ):
            pass

        # Missing Bearer token rejected.
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(f"/api/v1/ws?workspace_id={ws_id}"),
        ):
            pass

        # Invalid JWT rejected.
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                f"/api/v1/ws?workspace_id={ws_id}",
                headers={"authorization": "Bearer not-a-valid-jwt"},
            ),
        ):
            pass

        # Missing workspace_id rejected.
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                "/api/v1/ws",
                headers={"authorization": f"Bearer {token}"},
            ),
        ):
            pass

        # Unauthorized workspace rejected.
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                f"/api/v1/ws?workspace_id={ws_id}",
                headers={"authorization": f"Bearer {token}"},
            ),
        ):
            pass

        # Authorized workspace connects and responds to ping.
        allowed_member["allow"] = True
        with client.websocket_connect(
            f"/api/v1/ws?workspace_id={ws_id}",
            headers={
                "authorization": f"Bearer {token}",
                "origin": "http://localhost:3000",
            },
        ) as ws:
            welcome = ws.receive_json()
            assert welcome["type"] == "connected"
            assert welcome["workspace_id"] == str(ws_id)
            ws.send_text("ping")
            assert ws.receive_json() == {"type": "pong"}


async def test_worker_main_startup_and_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    from ev_masre_core import worker_main

    fake_settings = Settings(environment=Environment.TEST)
    monkeypatch.setattr(worker_main, "load_settings", lambda: fake_settings)
    monkeypatch.setattr(worker_main, "configure_logging", lambda _s: None)

    pg_inst = MagicMock()
    pg_inst.initialize = MagicMock()
    pg_inst.dispose = AsyncMock()
    pg_inst.session_factory = MagicMock()
    monkeypatch.setattr(worker_main, "PostgresManager", lambda _s: pg_inst)

    redis_inst = MagicMock()
    redis_inst.initialize = MagicMock()
    redis_inst.close = AsyncMock()
    redis_inst.client = FakeRedisStreams()
    monkeypatch.setattr(worker_main, "RedisManager", lambda _s: redis_inst)

    run_called = {"ok": False}

    async def _fake_run_forever(self: AsyncWorker) -> None:
        run_called["ok"] = True

    monkeypatch.setattr(AsyncWorker, "run_forever", _fake_run_forever)
    await worker_main._run_worker()
    assert run_called["ok"] is True
    pg_inst.initialize.assert_called_once()
    redis_inst.initialize.assert_called_once()
    redis_inst.close.assert_awaited_once()
    pg_inst.dispose.assert_awaited_once()
