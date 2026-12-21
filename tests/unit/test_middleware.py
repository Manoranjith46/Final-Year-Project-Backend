"""Unit tests for CORS, TrustedHost, security headers, request IDs, and body limits."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from ev_masre_core.app import create_app
from ev_masre_core.cache import RedisManager
from ev_masre_core.config import Environment, Settings
from ev_masre_core.persistence import PostgresManager


async def test_security_headers_cors_and_trusted_host(
    test_settings: Settings,
    fake_postgres: PostgresManager,
    fake_redis: RedisManager,
) -> None:
    app = create_app(
        test_settings,
        postgres_manager=fake_postgres,
        redis_manager=fake_redis,
        configure_app_logging=False,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        allowed = await client.get(
            "/api/v1/system/health",
            headers={"Origin": "http://localhost:3000", "X-Request-ID": "valid_req-01"},
        )
        assert allowed.status_code == 200
        assert allowed.headers["X-Request-ID"] == "valid_req-01"
        assert allowed.headers["X-Correlation-ID"] == "valid_req-01"
        assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
        assert allowed.headers["x-content-type-options"] == "nosniff"
        assert allowed.headers["x-frame-options"] == "DENY"
        assert allowed.headers["referrer-policy"] == "no-referrer"
        assert "strict-transport-security" not in allowed.headers

        disallowed = await client.get(
            "/api/v1/system/health",
            headers={"Origin": "https://evil.example"},
        )
        assert "access-control-allow-origin" not in disallowed.headers

        bad_host = await client.get(
            "/api/v1/system/health",
            headers={"Host": "evil.example"},
        )
        assert bad_host.status_code == 400

        # Malicious/oversized X-Request-ID is replaced with a fresh safe UUID hex.
        bad_id = await client.get(
            "/api/v1/system/health",
            headers={"X-Request-ID": "bad id with spaces\r\ninjection"},
        )
        assert bad_id.status_code == 200
        assert bad_id.headers["X-Request-ID"] != "bad id with spaces\r\ninjection"
        assert len(bad_id.headers["X-Request-ID"]) == 32


async def test_production_adds_hsts_and_disables_docs(
    fake_postgres: PostgresManager,
    fake_redis: RedisManager,
) -> None:
    prod_settings = Settings(
        environment=Environment.PRODUCTION,
        debug=False,
        allowed_hosts=["api.example.com"],
        cors_allowed_origins=["https://app.example.com"],
        database_url=SecretStr("postgresql+asyncpg://u:p@db.internal:5432/ev"),
        redis_url=SecretStr("rediss://:p@redis.internal:6379/0"),
        jwt_signing_key=SecretStr("prod-test-strong-signing-key-at-least-32-chars!!"),
        credential_encryption_key=SecretStr("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
    )
    app = create_app(
        prod_settings,
        postgres_manager=fake_postgres,
        redis_manager=fake_redis,
        configure_app_logging=False,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://api.example.com") as client:
        resp = await client.get("/api/v1/system/health")
        assert resp.status_code == 200
        assert "strict-transport-security" in resp.headers
        assert (await client.get("/api/v1/docs")).status_code == 404
        assert (await client.get("/api/v1/openapi.json")).status_code == 404


async def test_request_size_limit_content_length_and_streaming(
    test_settings: Settings,
    fake_postgres: PostgresManager,
    fake_redis: RedisManager,
) -> None:
    small_settings = test_settings.model_copy(update={"max_request_size_bytes": 1024})
    app = create_app(
        small_settings,
        postgres_manager=fake_postgres,
        redis_manager=fake_redis,
        configure_app_logging=False,
    )

    @app.post("/_test/echo-len")
    async def _echo_len(request: Request) -> dict[str, int]:
        return {"length": len(await request.body())}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        bad_cl = await client.post(
            "/_test/echo-len",
            content=b"abc",
            headers={"Content-Length": "not-a-number"},
        )
        assert bad_cl.status_code == 400
        assert bad_cl.json()["error"]["code"] == "invalid_content_length"

        too_big_cl = await client.post("/_test/echo-len", content=b"x" * 2048)
        assert too_big_cl.status_code == 413
        assert too_big_cl.json()["error"]["code"] == "request_too_large"
        assert "X-Request-ID" in too_big_cl.headers

        async def oversized_stream() -> AsyncIterator[bytes]:
            yield b"a" * 600
            yield b"b" * 600

        too_big_stream = await client.post("/_test/echo-len", content=oversized_stream())
        assert too_big_stream.status_code == 413
        assert too_big_stream.json()["error"]["code"] == "request_too_large"

        ok_resp = await client.post("/_test/echo-len", content=b"hello")
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {"length": 5}
