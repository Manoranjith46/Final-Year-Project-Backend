"""Async PostgreSQL connection lifecycle manager (SQLAlchemy 2.x + asyncpg)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ev_masre_core.config.settings import Settings
from ev_masre_core.observability.logging import get_logger
from ev_masre_core.shared.errors import DependencyUnavailableError

_logger = get_logger("persistence.postgres")


def _normalize_async_postgres_url(raw_url: str) -> str:
    """Ensure SQLAlchemy uses the ``postgresql+asyncpg`` dialect."""
    if raw_url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + raw_url.removeprefix("postgresql://")
    return raw_url


def _build_engine(settings: Settings) -> AsyncEngine:
    """Construct a configured SQLAlchemy :class:`AsyncEngine` without connecting."""
    url = _normalize_async_postgres_url(settings.database_url.get_secret_value())
    return create_async_engine(
        url,
        echo=settings.database_echo,
        pool_pre_ping=True,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        connect_args={"timeout": settings.database_connect_timeout_seconds},
    )


class PostgresManager:
    """Manages async PostgreSQL engine, session factory, readiness, and disposal.

    No network I/O occurs during module import or object construction.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        engine_factory: Callable[[Settings], AsyncEngine] | None = None,
    ) -> None:
        """Initialize the manager without opening network connections.

        Args:
            settings: Active validated :class:`Settings`.
            engine_factory: Optional factory override for unit tests.
        """
        self._settings = settings
        self._engine_factory = engine_factory or _build_engine
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    @property
    def is_initialized(self) -> bool:
        """Return ``True`` if the async engine and session factory are created."""
        return self._engine is not None and self._session_factory is not None

    def initialize(self) -> None:
        """Create the SQLAlchemy async engine and session factory idempotently."""
        if self._engine is not None and self._session_factory is not None:
            return
        self._engine = self._engine_factory(self._settings)
        self._session_factory = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        _logger.info("PostgreSQL async engine initialized.", extra={"dependency": "postgres"})

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        """Return the active async session factory or raise if uninitialized."""
        if self._session_factory is None:
            raise DependencyUnavailableError(
                "Database connection pool is not initialized.",
                details={"dependency": "postgres"},
            )
        return self._session_factory

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield a request-scoped :class:`AsyncSession` with safe rollback/close.

        Callers commit explicitly inside transactions; any unhandled exception
        triggers an automatic rollback before re-raising.
        """
        factory = self.session_factory
        async with factory() as db_session:
            try:
                yield db_session
            except BaseException:
                await db_session.rollback()
                raise

    async def check_readiness(self, *, timeout_seconds: float | None = None) -> float:
        """Execute a bounded read-only ``SELECT 1`` probe.

        Args:
            timeout_seconds: Optional probe deadline overriding settings.

        Returns:
            Probe latency in milliseconds.

        Raises:
            DependencyUnavailableError: On timeout, uninitialized pool, or error.
        """
        if self._engine is None:
            raise DependencyUnavailableError(
                "PostgreSQL dependency is not initialized.",
                details={"dependency": "postgres"},
            )
        deadline = (
            timeout_seconds
            if timeout_seconds is not None
            else self._settings.readiness_timeout_seconds
        )
        start = time.perf_counter()
        try:
            async with asyncio.timeout(deadline), self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except TimeoutError as exc:
            _logger.warning(
                "PostgreSQL readiness probe timed out.",
                extra={"dependency": "postgres", "error_code": "timeout"},
            )
            raise DependencyUnavailableError(
                "PostgreSQL readiness check timed out.",
                code="postgres_timeout",
                details={"dependency": "postgres"},
            ) from exc
        except Exception as exc:
            _logger.warning(
                "PostgreSQL readiness probe failed.",
                extra={"dependency": "postgres", "error_code": type(exc).__name__},
            )
            raise DependencyUnavailableError(
                "PostgreSQL is unavailable.",
                code="postgres_unavailable",
                details={"dependency": "postgres"},
            ) from exc
        return round((time.perf_counter() - start) * 1000.0, 2)

    async def dispose(self) -> None:
        """Idempotently dispose of the SQLAlchemy async engine and pool."""
        engine = self._engine
        self._engine = None
        self._session_factory = None
        if engine is not None:
            await engine.dispose()
            _logger.info("PostgreSQL async engine disposed.", extra={"dependency": "postgres"})
