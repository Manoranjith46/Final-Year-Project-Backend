"""Opt-in Redis integration tests using an isolated key prefix (never FLUSHDB/FLUSHALL).

Run explicitly with:
    TEST_REDIS_URL=redis://localhost:6379/15 uv run pytest -m redis_integration -v
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from ev_masre_core.auth.rate_limit import enforce_rate_limit
from ev_masre_core.config import Environment, Settings
from ev_masre_core.shared.errors import TooManyRequestsError


@pytest.mark.redis_integration
async def test_redis_rate_limit_integration() -> None:
    redis_url = os.getenv("TEST_REDIS_URL", "").strip()
    if not redis_url:
        pytest.skip("TEST_REDIS_URL is not set for isolated Redis integration tests.")
    settings = Settings(environment=Environment.TEST, auth_rate_limit_window_seconds=30)
    client = Redis.from_url(redis_url, decode_responses=True)
    ident = f"test-{uuid4().hex}"
    try:
        await enforce_rate_limit(client, settings, action="it_login", identifier=ident, limit=2)
        await enforce_rate_limit(client, settings, action="it_login", identifier=ident, limit=2)
        with pytest.raises(TooManyRequestsError):
            await enforce_rate_limit(client, settings, action="it_login", identifier=ident, limit=2)
    finally:
        await client.aclose()
