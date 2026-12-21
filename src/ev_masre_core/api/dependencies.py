"""FastAPI dependency injection providers for core infrastructure."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import cast

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.cache.redis import RedisClientProtocol, RedisManager
from ev_masre_core.config.settings import Settings
from ev_masre_core.persistence.postgres import PostgresManager


def get_settings(request: Request) -> Settings:
    """Return active :class:`Settings` stored on ``app.state``."""
    return cast(Settings, request.app.state.settings)


def get_postgres_manager(request: Request) -> PostgresManager:
    """Return active :class:`PostgresManager` stored on ``app.state``."""
    return cast(PostgresManager, request.app.state.postgres)


def get_redis_manager(request: Request) -> RedisManager:
    """Return active :class:`RedisManager` stored on ``app.state``."""
    return cast(RedisManager, request.app.state.redis)


async def get_db_session(
    postgres: PostgresManager = Depends(get_postgres_manager),  # noqa: B008
) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped async SQLAlchemy session with rollback safety."""
    async with postgres.session() as session:
        yield session


def get_redis_client(
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> RedisClientProtocol:
    """Return the active async Redis client."""
    return redis.client
