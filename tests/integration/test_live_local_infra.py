"""Opt-in live read-only connectivity tests for local Docker PostgreSQL & Redis.

Deselected by default. Run explicitly with:
    uv run pytest -m live_infra -v
"""

from __future__ import annotations

import pytest

from ev_masre_core.cache import RedisManager
from ev_masre_core.config import load_settings
from ev_masre_core.persistence import PostgresManager


@pytest.mark.live_infra
async def test_live_local_postgres_select_1() -> None:
    settings = load_settings()
    mgr = PostgresManager(settings)
    mgr.initialize()
    try:
        latency_ms = await mgr.check_readiness()
        assert latency_ms >= 0.0
    finally:
        await mgr.dispose()


@pytest.mark.live_infra
async def test_live_local_redis_ping() -> None:
    settings = load_settings()
    mgr = RedisManager(settings)
    mgr.initialize()
    try:
        latency_ms = await mgr.check_readiness()
        assert latency_ms >= 0.0
    finally:
        await mgr.close()
