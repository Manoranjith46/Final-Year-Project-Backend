"""Unit tests for Phase 7 contracts, state machine, streams transport, and handlers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from redis.exceptions import ResponseError

from ev_masre_core.shared.errors import ConflictError
from ev_masre_core.workflows.contracts import (
    CURRENT_MESSAGE_SCHEMA_VERSION,
    FailureCategory,
    JobMessageEnvelope,
    JobType,
    compute_retry_delay_seconds,
    is_retryable,
)
from ev_masre_core.workflows.handlers import (
    JobContext,
    JobHandlerRegistry,
    JobOutcome,
    build_default_registry,
    defer_ai_investigation_handler,
)
from ev_masre_core.workflows.state_machine import (
    build_worker_consumer_id,
    compute_lease_expiry,
    is_lease_valid,
    validate_job_transition,
)
from ev_masre_core.workflows.streams import (
    RedisStreamsTransport,
    stream_name_for_env,
)


class FakeRedisStreams:
    """In-memory Redis 7-compatible Streams fake for offline unit testing."""

    def __init__(self) -> None:
        """Initialize empty in-memory Redis Streams state."""
        self.groups: set[tuple[str, str]] = set()
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.acked: list[tuple[str, str, str]] = []
        self.seq = 0
        self.raise_on_xgroup: Exception | None = None
        self.raise_on_xadd: Exception | None = None

    async def xgroup_create(
        self, name: str, groupname: str, id: str = "$", mkstream: bool = False
    ) -> Any:
        """Create consumer group or raise BUSYGROUP if it already exists."""
        if self.raise_on_xgroup is not None:
            raise self.raise_on_xgroup
        key = (name, groupname)
        if key in self.groups:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        self.groups.add(key)
        if mkstream:
            self.streams.setdefault(name, [])
        return True

    async def xadd(self, name: str, fields: dict[str, str]) -> Any:
        """Append message to in-memory stream."""
        if self.raise_on_xadd is not None:
            raise self.raise_on_xadd
        self.seq += 1
        msg_id = f"{self.seq}-0"
        self.streams.setdefault(name, []).append((msg_id, dict(fields)))
        return msg_id

    async def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> Any:
        """Consume messages from in-memory stream."""
        out: list[tuple[str, list[tuple[str, dict[str, str]]]]] = []
        for s_name in streams:
            items = self.streams.get(s_name, [])
            if items:
                take = items[:count] if count else items
                self.streams[s_name] = items[len(take) :]
                out.append((s_name, take))
        return out

    async def xack(self, name: str, groupname: str, *ids: str) -> Any:
        """Record acknowledged message IDs."""
        for mid in ids:
            self.acked.append((name, groupname, mid))
        return len(ids)

    async def xpending(self, name: str, groupname: str) -> Any:
        """Return pending count for in-memory stream."""
        return {"pending": len(self.streams.get(name, []))}

    async def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> Any:
        """Return simulated stale entries for recovery testing."""
        items = list(self.streams.get(name, []))[: (count or 20)]
        return ("0-0", items, [])


def test_envelope_validation_and_extra_forbidden() -> None:
    env = JobMessageEnvelope(
        job_id=uuid4(),
        job_type=JobType.MONITORING_ITERATION.value,
        correlation_id="corr-1",
    )
    assert env.schema_version == CURRENT_MESSAGE_SCHEMA_VERSION
    with pytest.raises(ValidationError):
        JobMessageEnvelope(
            job_id=uuid4(),
            job_type="monitoring.iteration",
            correlation_id="corr-1",
            secret="forbidden",  # type: ignore[call-arg]
        )


def test_retry_classification_and_backoff() -> None:
    assert is_retryable(FailureCategory.TRANSIENT_CONNECTOR) is True
    assert is_retryable(FailureCategory.CONNECTION_TIMEOUT) is True
    assert is_retryable(FailureCategory.RATE_LIMITED) is True
    assert is_retryable(FailureCategory.INVALID_CONFIG) is False
    assert is_retryable(FailureCategory.AUTHORIZATION_FAILURE) is False
    assert is_retryable(FailureCategory.UNSUPPORTED_JOB_TYPE) is False

    assert compute_retry_delay_seconds(1, base_seconds=2.0, use_jitter=False) == 2.0
    assert compute_retry_delay_seconds(3, base_seconds=2.0, use_jitter=False) == 8.0
    assert (
        compute_retry_delay_seconds(10, base_seconds=2.0, max_seconds=30.0, use_jitter=False)
        == 30.0
    )
    assert compute_retry_delay_seconds(1, retry_after_seconds=12.0, max_seconds=30.0) == 12.0
    jittered = compute_retry_delay_seconds(2, base_seconds=2.0, max_seconds=30.0, use_jitter=True)
    assert 4.0 <= jittered <= 5.0


def test_state_machine_and_lease_helpers() -> None:
    validate_job_transition("queued", "running")
    validate_job_transition("running", "succeeded")
    validate_job_transition("running", "retrying")
    validate_job_transition("dlq", "queued")
    with pytest.raises(ConflictError):
        validate_job_transition("succeeded", "running")
    with pytest.raises(ConflictError):
        validate_job_transition("cancelled", "queued")

    now = datetime.now(tz=UTC)
    expiry = compute_lease_expiry(now, lease_seconds=5)
    assert expiry >= now + timedelta(seconds=10)
    assert is_lease_valid(locked_by="w1", locked_until=expiry, worker_id="w1", now=now) is True
    assert is_lease_valid(locked_by="w2", locked_until=expiry, worker_id="w1", now=now) is False
    assert is_lease_valid(locked_by="w1", locked_until=None, worker_id="w1", now=now) is False
    assert is_lease_valid(locked_by="w1", locked_until=now, worker_id="w1", now=now) is False
    cid = build_worker_consumer_id(hostname="hostA", pid=42, instance_id=uuid4())
    assert cid.startswith("worker-hostA-42-")


async def test_streams_transport_roundtrip_and_malformed() -> None:
    fake = FakeRedisStreams()
    transport = RedisStreamsTransport(fake)
    sname = stream_name_for_env(environment="Test", base_name="Jobs")
    assert sname == "ev:test:jobs"

    await transport.ensure_group(stream_name=sname, group_name="g1")
    # BUSYGROUP is swallowed idempotently.
    await transport.ensure_group(stream_name=sname, group_name="g1")

    env = JobMessageEnvelope(
        job_id=uuid4(),
        job_type=JobType.EVENT_PROCESS.value,
        correlation_id="corr-stream",
    )
    msg_id = await transport.publish(stream_name=sname, envelope=env)
    assert msg_id == "1-0"

    # Inject malformed entries (unsupported version + missing envelope).
    await fake.xadd(sname, {"schema_version": "99.0", "envelope": "{}"})
    await fake.xadd(sname, {"schema_version": "1.0", "envelope": ""})

    entries, malformed = await transport.read_group(
        stream_name=sname, group_name="g1", consumer_name="c1", count=10, block_ms=100
    )
    assert len(entries) == 1
    assert entries[0].envelope.job_id == env.job_id
    assert len(malformed) == 2

    assert await transport.ack(stream_name=sname, group_name="g1", message_id=msg_id) == 1
    assert await transport.pending_summary(stream_name=sname, group_name="g1") == {"pending": 0}

    # Verify autoclaim parses valid entries and flags malformed.
    await transport.publish(stream_name=sname, envelope=env)
    await fake.xadd(sname, {"schema_version": "2.0", "envelope": "{}"})
    await fake.xadd(sname, {})
    reclaimed, bad = await transport.autoclaim_stale(
        stream_name=sname, group_name="g1", consumer_name="c2"
    )
    assert len(reclaimed) == 1
    assert len(bad) == 1

    fake.raise_on_xgroup = ResponseError("ERR unexpected redis error")
    with pytest.raises(ResponseError):
        await transport.ensure_group(stream_name=sname, group_name="g2")


async def test_handler_registry_and_deferred_ai() -> None:
    async def dummy(_session: Any, _ctx: JobContext) -> JobOutcome:
        return JobOutcome(status="succeeded")

    reg = build_default_registry(
        monitoring_handler=dummy,
        watch_activate_handler=dummy,
        watch_deactivate_handler=dummy,
        event_process_handler=dummy,
        evidence_collect_handler=dummy,
    )
    assert JobType.AI_INVESTIGATION_PENDING.value in reg.registered_types()
    assert len(reg.registered_types()) == 6

    with pytest.raises(ValueError, match="already registered"):
        reg.register(JobType.MONITORING_ITERATION, dummy)

    empty_reg = JobHandlerRegistry()
    assert empty_reg.get("missing") is None

    env = JobMessageEnvelope(
        job_id=uuid4(), job_type=JobType.AI_INVESTIGATION_PENDING.value, correlation_id="c"
    )
    ctx = JobContext(job_id=env.job_id, worker_id="w1", correlation_id="c", envelope=env, attempt=1)
    outcome = await defer_ai_investigation_handler(None, ctx)  # type: ignore[arg-type]
    assert outcome.status == "deferred"
