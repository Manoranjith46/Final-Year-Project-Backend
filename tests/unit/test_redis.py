"""Unit tests for async Redis connection lifecycle manager."""

from __future__ import annotations

import asyncio

import pytest
from tests.conftest import FakeRedisClient

from ev_masre_core.cache import RedisManager
from ev_masre_core.config import Settings
from ev_masre_core.shared.errors import DependencyUnavailableError


async def test_redis_uninitialized_errors(test_settings: Settings) -> None:
    mgr = RedisManager(test_settings)
    assert mgr.is_initialized is False
    with pytest.raises(DependencyUnavailableError, match="not initialized"):
        _ = mgr.client
    with pytest.raises(DependencyUnavailableError, match="not initialized"):
        await mgr.check_readiness()


async def test_redis_initialize_ping_and_close(test_settings: Settings) -> None:
    client = FakeRedisClient()
    mgr = RedisManager(test_settings, client_factory=lambda _s: client)
    mgr.initialize()
    mgr.initialize()  # idempotent
    assert mgr.is_initialized is True
    assert mgr.client is client

    latency = await mgr.check_readiness()
    assert latency >= 0.0
    assert client.ping_calls == 1

    await mgr.close()
    assert client.closed is True
    assert mgr.is_initialized is False
    await mgr.close()  # idempotent


async def test_redis_failure_falsy_and_timeout(test_settings: Settings) -> None:
    failing = RedisManager(
        test_settings,
        client_factory=lambda _s: FakeRedisClient(fail_exc=ConnectionError("refused")),
    )
    failing.initialize()
    with pytest.raises(DependencyUnavailableError) as exc_info:
        await failing.check_readiness()
    assert exc_info.value.code == "redis_unavailable"

    falsy = RedisManager(
        test_settings,
        client_factory=lambda _s: FakeRedisClient(ping_result=False),
    )
    falsy.initialize()
    with pytest.raises(DependencyUnavailableError) as falsy_info:
        await falsy.check_readiness()
    assert falsy_info.value.code == "redis_unavailable"

    class SlowRedis:
        async def ping(self) -> bool:
            await asyncio.sleep(0.5)
            return True

        async def aclose(self) -> None:
            return None

    slow = RedisManager(test_settings, client_factory=lambda _s: SlowRedis())
    slow.initialize()
    with pytest.raises(DependencyUnavailableError) as timeout_info:
        await slow.check_readiness(timeout_seconds=0.02)
    assert timeout_info.value.code == "redis_timeout"
