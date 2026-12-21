"""System health (liveness) and readiness endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import (
    get_db_session,
    get_postgres_manager,
    get_redis_manager,
    get_settings,
)
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.cache.redis import RedisManager
from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.schemas import (
    IntegrationStatusEntry,
    IntegrationStatusListResponse,
)
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.postgres import PostgresManager
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import DependencyUnavailableError
from ev_masre_core.shared.schemas import (
    DependencyStatus,
    ReadinessResponse,
    SystemHealthResponse,
)

router = APIRouter(prefix="/system", tags=["System"])


@router.get(
    "/health",
    response_model=SystemHealthResponse,
    summary="Application liveness check",
    description="Returns process liveness metadata without probing backing dependencies.",
)
async def system_health(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> SystemHealthResponse:
    """Report basic application liveness without calling PostgreSQL or Redis."""
    return SystemHealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment.value,
        timestamp=datetime.now(tz=UTC),
    )


@router.get(
    "/readiness",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse, "description": "Dependency unavailable"}},
    summary="Application readiness check",
    description="Probes PostgreSQL and Redis with bounded deadlines.",
)
async def system_readiness(
    response: Response,
    settings: Settings = Depends(get_settings),  # noqa: B008
    postgres: PostgresManager = Depends(get_postgres_manager),  # noqa: B008
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> ReadinessResponse:
    """Check PostgreSQL and Redis readiness and return HTTP 200 or 503."""
    dependencies: dict[str, DependencyStatus] = {}
    all_ready = True

    try:
        pg_latency = await postgres.check_readiness(
            timeout_seconds=settings.readiness_timeout_seconds
        )
        dependencies["postgres"] = DependencyStatus(status="ok", latency_ms=pg_latency)
    except DependencyUnavailableError:
        dependencies["postgres"] = DependencyStatus(status="unavailable", latency_ms=None)
        all_ready = False

    try:
        redis_latency = await redis.check_readiness(
            timeout_seconds=settings.readiness_timeout_seconds
        )
        dependencies["redis"] = DependencyStatus(status="ok", latency_ms=redis_latency)
    except DependencyUnavailableError:
        dependencies["redis"] = DependencyStatus(status="unavailable", latency_ms=None)
        all_ready = False

    overall_status: Literal["ready", "not_ready"] = "ready" if all_ready else "not_ready"
    if not all_ready:
        response.status_code = 503

    return ReadinessResponse(
        status=overall_status,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment.value,
        dependencies=dependencies,
        timestamp=datetime.now(tz=UTC),
    )


@router.get(
    "/integrations/status",
    response_model=IntegrationStatusListResponse,
    summary="Stored historical status for accessible integrations",
)
async def system_integrations_status(
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IntegrationStatusListResponse:
    """Return stored historical probe statuses (never runs live provider requests)."""
    rows = await UnitOfWork(session).integrations.list_enabled_for_user(user_id=current_user.id)
    return IntegrationStatusListResponse(
        items=[
            IntegrationStatusEntry(
                integration_id=row.id,
                workspace_id=row.workspace_id,
                provider_type=row.provider_type,
                name=row.name,
                is_enabled=row.is_enabled,
                health_status=row.health_status,
                last_checked_at=row.last_checked_at,
            )
            for row in rows
        ]
    )
