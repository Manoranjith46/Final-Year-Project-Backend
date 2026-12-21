"""Opt-in Redis 7 Streams integration test using an isolated namespace.

Run explicitly when Docker Redis is running:
    uv run pytest -m redis_integration
"""

from __future__ import annotations

import os
from typing import cast
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from ev_masre_core.workflows.contracts import JobMessageEnvelope, JobType
from ev_masre_core.workflows.streams import (
    RedisStreamsClientProtocol,
    RedisStreamsTransport,
)


@pytest.mark.redis_integration
async def test_redis_streams_roundtrip_isolated() -> None:
    redis_url = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
    client = Redis.from_url(redis_url, decode_responses=True)
    stream_name = f"ev:test:isolated:{uuid4().hex}"
    group_name = f"g-{uuid4().hex[:8]}"
    transport = RedisStreamsTransport(cast(RedisStreamsClientProtocol, client))
    try:
        await transport.ensure_group(stream_name=stream_name, group_name=group_name)
        env = JobMessageEnvelope(
            job_id=uuid4(),
            job_type=JobType.EVENT_PROCESS.value,
            correlation_id="integration-test",
        )
        msg_id = await transport.publish(stream_name=stream_name, envelope=env)
        entries, malformed = await transport.read_group(
            stream_name=stream_name,
            group_name=group_name,
            consumer_name="it-consumer",
            count=5,
            block_ms=100,
        )
        assert not malformed
        assert len(entries) == 1
        assert entries[0].envelope.job_id == env.job_id
        assert (
            await transport.ack(stream_name=stream_name, group_name=group_name, message_id=msg_id)
            == 1
        )
    finally:
        # Delete only our isolated test stream — NEVER FLUSHDB / FLUSHALL.
        await client.delete(stream_name)
        await client.aclose()
