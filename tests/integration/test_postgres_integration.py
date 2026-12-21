"""Opt-in PostgreSQL integration tests for an isolated disposable test database.

Deselected by default. NEVER run against production, staging, or shared dev DBs.
Run explicitly with:
    TEST_DATABASE_URL=postgresql+asyncpg://.../<name>_test uv run pytest -m pg_integration -v
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from tests.fixtures.seed import build_synthetic_seed

from ev_masre_core.persistence import Base, UnitOfWork
from ev_masre_core.persistence.enums import OutboxStatus
from ev_masre_core.persistence.models import Incident, OutboxEvent
from ev_masre_core.shared.errors import ConflictError


def _get_safe_test_db_url() -> str:
    url = os.getenv("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set for isolated PostgreSQL integration tests.")
    db_name = urlsplit(url).path.lstrip("/").lower()
    if any(token in db_name for token in ("prod", "staging")) or "test" not in db_name:
        raise RuntimeError(
            f"Refusing to run destructive integration tests against '{db_name}'. "
            "Database name must explicitly contain 'test' and not 'prod'/'staging'."
        )
    return url


@pytest.mark.pg_integration
async def test_pg_schema_constraints_isolation_and_atomic_outbox() -> None:
    url = _get_safe_test_db_url()
    engine = create_async_engine(url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    seed = build_synthetic_seed()
    try:
        async with engine.begin() as conn:
            result = await conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
            )
            existing = {row[0] for row in result.fetchall()}
            assert set(Base.metadata.tables.keys()).issubset(existing)

        async with session_factory() as session, UnitOfWork(session) as uow:
            await uow.users.add(seed.user_alpha)
            await uow.users.add(seed.user_beta)
            await uow.workspaces.add(seed.workspace_alpha)
            await uow.workspaces.add(seed.workspace_beta)
            await uow.projects.add(seed.project_alpha)
            await uow.incidents.add(seed.incident_alpha)
            await uow.outbox.add(
                OutboxEvent(
                    workspace_id=seed.workspace_alpha.id,
                    stream_name="stream:investigations",
                    event_type="incident.created",
                    aggregate_type="incident",
                    aggregate_id=seed.incident_alpha.id,
                    payload={"incident_id": str(seed.incident_alpha.id)},
                    correlation_id=seed.incident_alpha.correlation_id,
                    status=OutboxStatus.PENDING.value,
                    available_at=seed.incident_alpha.detected_at,
                )
            )
            await uow.commit()

        # Cross-workspace read returns None.
        async with session_factory() as session, UnitOfWork(session) as uow:
            assert (
                await uow.incidents.get_by_id(
                    workspace_id=seed.workspace_beta.id,
                    project_id=seed.project_alpha.id,
                    incident_id=seed.incident_alpha.id,
                )
                is None
            )

        # Cross-workspace composite FK violation fails closed.
        bad_incident = Incident(
            workspace_id=seed.workspace_beta.id,
            project_id=seed.project_alpha.id,
            title="Cross-tenant forbidden",
            symptom_summary="Must fail FK",
            service_names=["svc"],
            correlation_id="corr-bad-fk",
            detected_at=seed.incident_alpha.detected_at,
        )
        async with session_factory() as session, UnitOfWork(session) as uow:
            with pytest.raises(ConflictError):
                await uow.incidents.add(bad_incident)
            await uow.rollback()
    finally:
        await engine.dispose()
