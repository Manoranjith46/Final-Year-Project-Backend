"""Unit tests for async PostgreSQL connection lifecycle manager."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from tests.conftest import FakeEngine

from ev_masre_core.config import Settings
from ev_masre_core.persistence import NAMING_CONVENTION, Base, PostgresManager
from ev_masre_core.persistence.postgres import _normalize_async_postgres_url
from ev_masre_core.shared.errors import DependencyUnavailableError


def test_metadata_base_and_url_normalization() -> None:
    assert "pk" in NAMING_CONVENTION
    assert len(Base.metadata.tables) == 39
    assert _normalize_async_postgres_url("postgresql://u:p@h:5432/db") == (
        "postgresql+asyncpg://u:p@h:5432/db"
    )
    assert _normalize_async_postgres_url("postgresql+asyncpg://u:p@h:5432/db") == (
        "postgresql+asyncpg://u:p@h:5432/db"
    )


async def test_postgres_uninitialized_errors(test_settings: Settings) -> None:
    mgr = PostgresManager(test_settings)
    assert mgr.is_initialized is False
    with pytest.raises(DependencyUnavailableError, match="not initialized"):
        _ = mgr.session_factory
    with pytest.raises(DependencyUnavailableError, match="not initialized"):
        await mgr.check_readiness()


async def test_postgres_initialize_readiness_and_dispose(test_settings: Settings) -> None:
    engine = FakeEngine()
    mgr = PostgresManager(test_settings, engine_factory=lambda _s: engine)  # type: ignore[arg-type, return-value]
    mgr.initialize()
    mgr.initialize()  # idempotent
    assert mgr.is_initialized is True

    latency = await mgr.check_readiness()
    assert latency >= 0.0
    assert engine.connection.executed == ["SELECT 1"]

    await mgr.dispose()
    assert engine.disposed is True
    assert mgr.is_initialized is False
    await mgr.dispose()  # idempotent


async def test_postgres_session_rollback_on_error(test_settings: Settings) -> None:
    events: list[str] = []

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            events.append("enter")
            return self

        async def __aexit__(self, *args: object) -> None:
            events.append("exit")

        async def rollback(self) -> None:
            events.append("rollback")

    class FakeFactory:
        def __call__(self) -> FakeSession:
            return FakeSession()

    mgr = PostgresManager(test_settings, engine_factory=lambda _s: FakeEngine())  # type: ignore[arg-type, return-value]
    mgr._session_factory = FakeFactory()  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="boom"):
        async with mgr.session():
            raise RuntimeError("boom")

    assert events == ["enter", "rollback", "exit"]


async def test_postgres_readiness_failure_and_timeout(test_settings: Settings) -> None:
    failing_engine = FakeEngine(fail_exc=ConnectionRefusedError("down"))
    mgr = PostgresManager(test_settings, engine_factory=lambda _s: failing_engine)  # type: ignore[arg-type, return-value]
    mgr.initialize()
    with pytest.raises(DependencyUnavailableError) as exc_info:
        await mgr.check_readiness()
    assert exc_info.value.code == "postgres_unavailable"

    class SlowConnection:
        async def __aenter__(self) -> SlowConnection:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def execute(self, _stmt: Any) -> None:
            await asyncio.sleep(0.5)

    class SlowEngine:
        def connect(self) -> SlowConnection:
            return SlowConnection()

        async def dispose(self) -> None:
            return None

    slow_mgr = PostgresManager(test_settings, engine_factory=lambda _s: SlowEngine())  # type: ignore[arg-type, return-value]
    slow_mgr.initialize()
    with pytest.raises(DependencyUnavailableError) as timeout_info:
        await slow_mgr.check_readiness(timeout_seconds=0.02)
    assert timeout_info.value.code == "postgres_timeout"
