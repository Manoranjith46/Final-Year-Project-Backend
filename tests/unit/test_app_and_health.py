"""Unit tests for FastAPI app factory, lifespan, OpenAPI, and system endpoints."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from tests.conftest import FakeEngine, FakeRedisClient

from ev_masre_core.app import create_app
from ev_masre_core.cache import RedisManager
from ev_masre_core.config import Settings
from ev_masre_core.persistence import PostgresManager


async def test_openapi_and_lifespan_startup_shutdown(test_settings: Settings) -> None:
    pg_engine = FakeEngine()
    redis_client = FakeRedisClient()
    pg_mgr = PostgresManager(test_settings, engine_factory=lambda _s: pg_engine)  # type: ignore[arg-type, return-value]
    redis_mgr = RedisManager(test_settings, client_factory=lambda _s: redis_client)

    app = create_app(
        test_settings,
        postgres_manager=pg_mgr,
        redis_manager=redis_mgr,
        configure_app_logging=False,
    )
    assert pg_mgr.is_initialized is False
    assert redis_mgr.is_initialized is False

    async with app.router.lifespan_context(app):
        assert pg_mgr.is_initialized is True
        assert redis_mgr.is_initialized is True
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            openapi = await client.get("/api/v1/openapi.json")
            assert openapi.status_code == 200
            spec = openapi.json()
            assert "/api/v1/system/health" in spec["paths"]
            assert "/api/v1/system/readiness" in spec["paths"]
            assert spec["info"]["title"] == test_settings.app_name

    assert pg_engine.disposed is True
    assert redis_client.closed is True


async def test_lifespan_cleans_up_on_partial_startup_failure(test_settings: Settings) -> None:
    pg_engine = FakeEngine()
    pg_mgr = PostgresManager(test_settings, engine_factory=lambda _s: pg_engine)  # type: ignore[arg-type, return-value]

    def _boom(_s: Settings) -> FakeRedisClient:
        raise RuntimeError("redis factory failed")

    redis_mgr = RedisManager(test_settings, client_factory=_boom)
    app = create_app(
        test_settings,
        postgres_manager=pg_mgr,
        redis_manager=redis_mgr,
        configure_app_logging=False,
    )
    with pytest.raises(RuntimeError, match="redis factory failed"):
        async with app.router.lifespan_context(app):
            pass

    assert pg_engine.disposed is True
    assert pg_mgr.is_initialized is False


async def test_health_and_readiness_all_scenarios(test_settings: Settings) -> None:
    cases = [
        ("both_ok", None, None, 200, "ready", "ok", "ok"),
        ("pg_down", ConnectionError("pg down"), None, 503, "not_ready", "unavailable", "ok"),
        ("redis_down", None, ConnectionError("rd down"), 503, "not_ready", "ok", "unavailable"),
        (
            "both_down",
            ConnectionError("pg down"),
            ConnectionError("rd down"),
            503,
            "not_ready",
            "unavailable",
            "unavailable",
        ),
    ]
    for _label, pg_err, rd_err, expected_code, expected_status, pg_state, rd_state in cases:
        pg_mgr = PostgresManager(
            test_settings,
            engine_factory=lambda _s, e=pg_err: FakeEngine(fail_exc=e),  # type: ignore[arg-type, misc, return-value]
        )
        redis_mgr = RedisManager(
            test_settings,
            client_factory=lambda _s, e=rd_err: FakeRedisClient(fail_exc=e),  # type: ignore[misc]
        )
        app = create_app(
            test_settings,
            postgres_manager=pg_mgr,
            redis_manager=redis_mgr,
            configure_app_logging=False,
        )
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                health = await client.get("/api/v1/system/health")
                assert health.status_code == 200
                health_json = health.json()
                assert health_json["status"] == "ok"
                assert health_json["service"] == test_settings.app_name
                assert "secret" not in health.text.lower()

                ready = await client.get("/api/v1/system/readiness")
                assert ready.status_code == expected_code
                ready_json = ready.json()
                assert ready_json["status"] == expected_status
                assert ready_json["dependencies"]["postgres"]["status"] == pg_state
                assert ready_json["dependencies"]["redis"]["status"] == rd_state
                assert "secret" not in ready.text.lower()
                assert "postgresql" not in ready.text.lower()
                assert "redis://" not in ready.text.lower()
