"""FastAPI application factory and resource lifecycle management."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ev_masre_core.api.error_handlers import register_exception_handlers
from ev_masre_core.api.middleware import register_middleware
from ev_masre_core.api.v1.router import api_v1_router
from ev_masre_core.auth.notifications import (
    DisabledPasswordResetNotifier,
    PasswordResetNotifier,
)
from ev_masre_core.cache.redis import RedisManager
from ev_masre_core.config.settings import Settings, load_settings
from ev_masre_core.integrations.connectors import build_default_provider_registry
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.integrations.registry import ProviderRegistry
from ev_masre_core.integrations.service import IntegrationService
from ev_masre_core.observability.logging import configure_logging, get_logger
from ev_masre_core.persistence.postgres import PostgresManager
from ev_masre_core.telemetry.service import TelemetryService

_logger = get_logger("app")


async def _shutdown_resources(
    postgres: PostgresManager,
    redis: RedisManager,
    *,
    timeout_seconds: float,
) -> None:
    """Safely close Redis and PostgreSQL pools within a bounded timeout."""
    try:
        async with asyncio.timeout(timeout_seconds):
            await asyncio.gather(
                redis.close(),
                postgres.dispose(),
                return_exceptions=True,
            )
    except TimeoutError:
        _logger.warning("Timed out waiting for resource shutdown.")


def create_app(
    settings: Settings | None = None,
    *,
    postgres_manager: PostgresManager | None = None,
    redis_manager: RedisManager | None = None,
    password_reset_notifier: PasswordResetNotifier | None = None,
    provider_registry: ProviderRegistry | None = None,
    integration_service: IntegrationService | None = None,
    configure_app_logging: bool = True,
) -> FastAPI:
    """Construct a configured FastAPI application without import-time network I/O.

    Args:
        settings: Optional validated settings; loads from environment when omitted.
        postgres_manager: Optional injected :class:`PostgresManager` for tests.
        redis_manager: Optional injected :class:`RedisManager` for tests.
        password_reset_notifier: Optional reset-token delivery port (defaults to disabled).
        provider_registry: Optional override for implemented connector providers.
        integration_service: Optional override for integration management service.
        configure_app_logging: Whether to install package logging handler.

    Returns:
        Configured :class:`FastAPI` instance.
    """
    active_settings = settings if settings is not None else load_settings()
    if configure_app_logging:
        configure_logging(active_settings)

    pg_mgr = postgres_manager if postgres_manager is not None else PostgresManager(active_settings)
    redis_mgr = redis_manager if redis_manager is not None else RedisManager(active_settings)
    notifier: PasswordResetNotifier = (
        password_reset_notifier
        if password_reset_notifier is not None
        else DisabledPasswordResetNotifier()
    )
    registry = (
        provider_registry if provider_registry is not None else build_default_provider_registry()
    )
    cipher = CredentialCipher(
        active_key_version=active_settings.credential_key_version,
        keys_b64={
            active_settings.credential_key_version: (
                active_settings.credential_encryption_key.get_secret_value()
            )
        },
    )
    int_service = (
        integration_service
        if integration_service is not None
        else IntegrationService(settings=active_settings, registry=registry, cipher=cipher)
    )
    tel_service = TelemetryService(settings=active_settings, cipher=cipher)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = active_settings
        app.state.postgres = pg_mgr
        app.state.redis = redis_mgr
        app.state.password_reset_notifier = notifier
        app.state.provider_registry = registry
        app.state.integration_service = int_service
        app.state.credential_cipher = cipher
        app.state.telemetry_service = tel_service
        _logger.info(
            "Starting EV-MASRE Core Backend.",
            extra={"event": "startup"},
        )
        try:
            pg_mgr.initialize()
            redis_mgr.initialize()
        except Exception:
            _logger.error(
                "Startup initialization failed; cleaning up partial resources.",
                extra={"event": "startup_failed"},
            )
            await _shutdown_resources(
                pg_mgr,
                redis_mgr,
                timeout_seconds=active_settings.shutdown_timeout_seconds,
            )
            raise
        try:
            yield
        finally:
            _logger.info(
                "Shutting down EV-MASRE Core Backend.",
                extra={"event": "shutdown"},
            )
            await _shutdown_resources(
                pg_mgr,
                redis_mgr,
                timeout_seconds=active_settings.shutdown_timeout_seconds,
            )

    docs_url = f"{active_settings.api_v1_prefix}/docs" if active_settings.docs_enabled else None
    redoc_url = f"{active_settings.api_v1_prefix}/redoc" if active_settings.docs_enabled else None
    openapi_url = (
        f"{active_settings.api_v1_prefix}/openapi.json" if active_settings.docs_enabled else None
    )

    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description=(
            "Control-plane backend for EV-MASRE (Phase 2 Foundation: configuration, "
            "observability, error handling, PostgreSQL/Redis lifecycle, and system health)."
        ),
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.postgres = pg_mgr
    app.state.redis = redis_mgr
    app.state.password_reset_notifier = notifier
    app.state.provider_registry = registry
    app.state.integration_service = int_service
    app.state.credential_cipher = cipher
    app.state.telemetry_service = tel_service

    register_exception_handlers(app)
    register_middleware(app, active_settings)
    app.include_router(api_v1_router, prefix=active_settings.api_v1_prefix)
    return app
