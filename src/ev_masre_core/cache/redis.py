"""Async Redis connection lifecycle manager compatible with Redis Streams."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Protocol, cast, runtime_checkable

from redis.asyncio import Redis

from ev_masre_core.config.settings import Settings
from ev_masre_core.observability.logging import get_logger
from ev_masre_core.shared.errors import DependencyUnavailableError

_logger = get_logger("cache.redis")


@runtime_checkable
class RedisClientProtocol(Protocol):
    """Minimal async protocol satisfied by ``redis.asyncio.Redis`` and test doubles."""

    async def ping(self) -> bool | str:
        """Execute a read-only ``PING`` check."""

    async def aclose(self) -> None:
        """Release underlying connections cleanly."""


def _build_redis_client(settings: Settings) -> RedisClientProtocol:
    """Construct an async Redis client without performing network I/O."""
    return cast(
        RedisClientProtocol,
        Redis.from_url(
            settings.redis_url.get_secret_value(),
            decode_responses=True,
            socket_connect_timeout=settings.redis_connect_timeout_seconds,
            socket_timeout=settings.redis_socket_timeout_seconds,
        ),
    )


class RedisManager:
    """Manages async Redis client lifecycle, readiness probes, and safe cleanup.

    No Redis commands other than read-only ``PING`` are executed in Phase 2.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        client_factory: Callable[[Settings], RedisClientProtocol] | None = None,
    ) -> None:
        """Initialize the manager without opening sockets.

        Args:
            settings: Active validated :class:`Settings`.
            client_factory: Optional factory override for unit tests.
        """
        self._settings = settings
        self._client_factory: Callable[[Settings], RedisClientProtocol] = (
            client_factory or _build_redis_client
        )
        self._client: RedisClientProtocol | None = None

    @property
    def is_initialized(self) -> bool:
        """Return ``True`` if an async Redis client has been created."""
        return self._client is not None

    def initialize(self) -> None:
        """Create the async Redis client idempotently."""
        if self._client is not None:
            return
        self._client = self._client_factory(self._settings)
        _logger.info("Redis async client initialized.", extra={"dependency": "redis"})

    @property
    def client(self) -> RedisClientProtocol:
        """Return the active Redis client or raise if uninitialized."""
        if self._client is None:
            raise DependencyUnavailableError(
                "Redis client is not initialized.",
                details={"dependency": "redis"},
            )
        return self._client

    async def check_readiness(self, *, timeout_seconds: float | None = None) -> float:
        """Execute a bounded read-only ``PING`` probe.

        Args:
            timeout_seconds: Optional probe deadline overriding settings.

        Returns:
            Probe latency in milliseconds.

        Raises:
            DependencyUnavailableError: On timeout, uninitialized client, or error.
        """
        if self._client is None:
            raise DependencyUnavailableError(
                "Redis dependency is not initialized.",
                details={"dependency": "redis"},
            )
        deadline = (
            timeout_seconds
            if timeout_seconds is not None
            else self._settings.readiness_timeout_seconds
        )
        start = time.perf_counter()
        try:
            async with asyncio.timeout(deadline):
                pong = await self._client.ping()
                if not pong:
                    raise RuntimeError("Redis PING returned falsy response.")
        except TimeoutError as exc:
            _logger.warning(
                "Redis readiness probe timed out.",
                extra={"dependency": "redis", "error_code": "timeout"},
            )
            raise DependencyUnavailableError(
                "Redis readiness check timed out.",
                code="redis_timeout",
                details={"dependency": "redis"},
            ) from exc
        except Exception as exc:
            _logger.warning(
                "Redis readiness probe failed.",
                extra={"dependency": "redis", "error_code": type(exc).__name__},
            )
            raise DependencyUnavailableError(
                "Redis is unavailable.",
                code="redis_unavailable",
                details={"dependency": "redis"},
            ) from exc
        return round((time.perf_counter() - start) * 1000.0, 2)

    async def close(self) -> None:
        """Idempotently close the async Redis client."""
        client = self._client
        self._client = None
        if client is not None:
            await client.aclose()
            _logger.info("Redis async client closed.", extra={"dependency": "redis"})
