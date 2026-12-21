"""Shared offline test fixtures for EV-MASRE Core Backend."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import SecretStr

from ev_masre_core.cache.redis import RedisManager
from ev_masre_core.config.settings import Environment, LogFormat, Settings
from ev_masre_core.persistence.postgres import PostgresManager
from ev_masre_core.shared.context import clear_request_context


class FakeRedisClient:
    """In-memory async Redis double supporting only PING and aclose."""

    def __init__(
        self, *, fail_exc: Exception | None = None, ping_result: bool | str = True
    ) -> None:
        """Initialize the fake Redis client."""
        self.fail_exc = fail_exc
        self.ping_result = ping_result
        self.ping_calls = 0
        self.closed = False

    async def ping(self) -> bool | str:
        """Return configured ping result or raise configured error."""
        self.ping_calls += 1
        if self.fail_exc is not None:
            raise self.fail_exc
        return self.ping_result

    async def aclose(self) -> None:
        """Mark the fake client as closed."""
        self.closed = True


class FakeConnection:
    """Async SQLAlchemy connection double."""

    def __init__(self, *, fail_exc: Exception | None = None) -> None:
        """Initialize the fake connection."""
        self.fail_exc = fail_exc
        self.executed: list[str] = []

    async def __aenter__(self) -> FakeConnection:
        """Enter async context."""
        return self

    async def __aexit__(self, *args: object) -> None:
        """Exit async context."""
        return None

    async def execute(self, statement: Any) -> None:
        """Record statement or raise configured error."""
        self.executed.append(str(statement))
        if self.fail_exc is not None:
            raise self.fail_exc


class FakeEngine:
    """Async SQLAlchemy engine double tracking connect() and dispose()."""

    def __init__(self, *, fail_exc: Exception | None = None) -> None:
        """Initialize the fake engine."""
        self.fail_exc = fail_exc
        self.disposed = False
        self.connection = FakeConnection(fail_exc=fail_exc)

    def connect(self) -> FakeConnection:
        """Return the fake connection."""
        return self.connection

    async def dispose(self) -> None:
        """Mark the fake engine as disposed."""
        self.disposed = True


@pytest.fixture(autouse=True)
def _reset_contextvars() -> Any:
    clear_request_context()
    yield
    clear_request_context()


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated offline test settings."""
    return Settings(
        environment=Environment.TEST,
        app_name="EV-MASRE Test",
        app_version="0.1.0-test",
        debug=False,
        log_level="WARNING",
        log_format=LogFormat.JSON,
        allowed_hosts=["testserver", "localhost", "127.0.0.1"],
        cors_allowed_origins=["http://localhost:3000"],
        database_url=SecretStr("postgresql+asyncpg://test:secret@localhost:5432/ev_masre_test"),
        redis_url=SecretStr("redis://:secret@localhost:6379/15"),
        max_request_size_bytes=4096,
    )


@pytest.fixture
def fake_postgres(test_settings: Settings) -> PostgresManager:
    """Return a PostgresManager backed by :class:`FakeEngine`."""
    return PostgresManager(test_settings, engine_factory=lambda _s: FakeEngine())  # type: ignore[arg-type, return-value]


@pytest.fixture
def fake_redis(test_settings: Settings) -> RedisManager:
    """Return a RedisManager backed by :class:`FakeRedisClient`."""
    return RedisManager(test_settings, client_factory=lambda _s: FakeRedisClient())
