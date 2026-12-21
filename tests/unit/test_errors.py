"""Unit tests for centralized exception handling and error envelope."""

from __future__ import annotations

from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from ev_masre_core.app import create_app
from ev_masre_core.config import Settings
from ev_masre_core.persistence import PostgresManager
from ev_masre_core.shared.errors import (
    ConflictError,
    DependencyUnavailableError,
    NotFoundError,
    ValidationAppError,
)


class _SampleBody(BaseModel):
    count: int


def _make_error_test_app(
    settings: Settings,
    fake_postgres: PostgresManager,
    fake_redis: object,
) -> object:
    app = create_app(
        settings,
        postgres_manager=fake_postgres,
        redis_manager=fake_redis,  # type: ignore[arg-type]
        configure_app_logging=False,
    )

    @app.get("/_test/not-found")
    async def _not_found() -> None:
        raise NotFoundError("Widget not found.")

    @app.get("/_test/conflict")
    async def _conflict() -> None:
        raise ConflictError("Duplicate item.")

    @app.get("/_test/bad-input")
    async def _bad_input() -> None:
        raise ValidationAppError("Bad parameter.")

    @app.get("/_test/dep-down")
    async def _dep_down() -> None:
        raise DependencyUnavailableError("Backing store unavailable.")

    @app.get("/_test/http-headers")
    async def _http_headers() -> None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.post("/_test/validate")
    async def _validate(body: _SampleBody) -> dict[str, int]:
        return {"count": body.count}

    @app.get("/_test/boom")
    async def _boom() -> None:
        raise RuntimeError("SELECT * FROM users WHERE password='LeakPassword'")

    return app


async def test_error_handlers_emit_normalized_envelope(
    test_settings: Settings,
    fake_postgres: PostgresManager,
    fake_redis: object,
) -> None:
    app = _make_error_test_app(test_settings, fake_postgres, fake_redis)
    transport = ASGITransport(app=app, raise_app_exceptions=False)  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_404 = await client.get("/_test/not-found", headers={"X-Request-ID": "r-404"})
        assert r_404.status_code == 404
        assert r_404.json()["error"]["code"] == "not_found"
        assert r_404.json()["error"]["request_id"] == "r-404"
        assert r_404.headers["X-Request-ID"] == "r-404"

        r_409 = await client.get("/_test/conflict")
        assert r_409.status_code == 409
        assert r_409.json()["error"]["code"] == "conflict"

        r_400 = await client.get("/_test/bad-input")
        assert r_400.status_code == 400
        assert r_400.json()["error"]["code"] == "validation_error"

        r_503 = await client.get("/_test/dep-down")
        assert r_503.status_code == 503
        assert r_503.json()["error"]["code"] == "dependency_unavailable"

        r_401 = await client.get("/_test/http-headers")
        assert r_401.status_code == 401
        assert r_401.headers["www-authenticate"] == "Bearer"
        assert r_401.json()["error"]["code"] == "unauthorized"

        r_422 = await client.post("/_test/validate", json={"count": "not-an-int"})
        assert r_422.status_code == 422
        assert r_422.json()["error"]["code"] == "validation_error"
        assert r_422.json()["error"]["details"]["errors"]

        r_unknown = await client.get("/does-not-exist")
        assert r_unknown.status_code == 404
        assert r_unknown.json()["error"]["code"] == "not_found"

        r_500 = await client.get("/_test/boom")
        assert r_500.status_code == 500
        body = r_500.json()
        assert body["error"]["code"] == "internal_error"
        assert "LeakPassword" not in r_500.text
        assert "SELECT * FROM" not in r_500.text
        assert "Traceback" not in r_500.text
