"""Offline unit tests for Argon2id, JWT, RBAC, cookies, CSRF, rate limit, and auth settings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
import pytest
from pydantic import SecretStr
from starlette.requests import Request

from ev_masre_core.auth.csrf import verify_csrf_origin
from ev_masre_core.auth.passwords import (
    hash_password,
    needs_rehash,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)
from ev_masre_core.auth.rate_limit import enforce_rate_limit
from ev_masre_core.auth.rbac import can_assign_role, has_permission, permissions_for_role
from ev_masre_core.auth.tokens import (
    create_access_token,
    digest_token,
    generate_opaque_token,
    verify_access_token,
)
from ev_masre_core.config import Environment, Settings
from ev_masre_core.shared.errors import (
    DependencyUnavailableError,
    ForbiddenError,
    TooManyRequestsError,
    UnauthorizedError,
    ValidationAppError,
)


def _auth_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": Environment.TEST,
        "jwt_signing_key": SecretStr("unit-test-strong-secret-key-at-least-32-bytes!"),
        "cors_allowed_origins": ["https://app.example.test"],
        "refresh_cookie_secure": True,
    }
    base.update(overrides)
    return Settings(**base)


async def test_argon2id_hashing_and_password_policy() -> None:
    validate_password_policy("StrongPass123!")
    with pytest.raises(ValidationAppError, match="at least 12"):
        validate_password_policy("Short1!")
    with pytest.raises(ValidationAppError, match="must not exceed"):
        validate_password_policy("A" * 129 + "a1")
    with pytest.raises(ValidationAppError, match="uppercase"):
        validate_password_policy("alllowercase123")

    hashed = await hash_password("StrongPass123!")
    assert hashed.startswith("$argon2id$")
    assert "StrongPass123!" not in hashed
    assert await verify_password(hashed, "StrongPass123!") is True
    assert await verify_password(hashed, "WrongPass123!") is False
    assert await verify_password("not-a-valid-hash", "StrongPass123!") is False
    assert needs_rehash(hashed) is False
    assert needs_rehash("corrupt") is False
    await verify_dummy_password("anything")


def test_jwt_validation_and_negative_cases() -> None:
    settings = _auth_settings()
    user_id = uuid4()
    session_id = uuid4()
    token, expires = create_access_token(settings, user_id=user_id, session_id=session_id)
    assert expires > datetime.now(tz=UTC)

    claims = verify_access_token(settings, token)
    assert claims.user_id == user_id
    assert claims.session_id == session_id

    # Invalid signature
    other = _auth_settings(jwt_signing_key=SecretStr("different-strong-secret-key-at-least-32!"))
    with pytest.raises(UnauthorizedError):
        verify_access_token(other, token)

    # Expired token
    expired_tok, _ = create_access_token(
        settings,
        user_id=user_id,
        session_id=session_id,
        now=datetime.now(tz=UTC) - timedelta(hours=2),
    )
    with pytest.raises(UnauthorizedError, match="expired"):
        verify_access_token(settings, expired_tok)

    # Wrong issuer / audience / token type
    wrong_iss = _auth_settings(jwt_issuer="other-issuer")
    with pytest.raises(UnauthorizedError):
        verify_access_token(wrong_iss, token)

    wrong_aud = _auth_settings(jwt_audience="other-aud")
    with pytest.raises(UnauthorizedError):
        verify_access_token(wrong_aud, token)

    now = datetime.now(tz=UTC)
    wrong_typ = jwt.encode(
        {
            "sub": str(user_id),
            "sid": str(session_id),
            "typ": "refresh",
            "jti": "1",
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        },
        settings.jwt_signing_key.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError, match="token type"):
        verify_access_token(settings, wrong_typ)

    # Unsigned token (alg=none) rejected
    unsigned = jwt.encode({"sub": str(user_id)}, "", algorithm="none")
    with pytest.raises(UnauthorizedError):
        verify_access_token(settings, unsigned)

    # Opaque tokens are high-entropy and SHA-256 digested
    raw = generate_opaque_token(32)
    assert len(raw) >= 40
    assert len(digest_token(raw)) == 64


def test_rbac_matrix_and_delegated_role_checks() -> None:
    assert has_permission("admin", "workspace:manage_members") is True
    assert has_permission("viewer", "workspace:manage_members") is False
    assert has_permission("operator", "approval:decide") is False
    assert has_permission("approver", "approval:decide") is True
    assert has_permission("unknown_role", "incident:read") is False
    assert permissions_for_role("nonexistent") == frozenset()

    assert can_assign_role(actor_role="lead", target_role="operator") is True
    assert can_assign_role(actor_role="lead", target_role="admin") is False
    assert can_assign_role(actor_role="viewer", target_role="operator") is False
    assert can_assign_role(actor_role="admin", target_role="unknown") is False


def test_auth_production_settings_safeguards() -> None:
    with pytest.raises(ValueError, match="JWT_SIGNING_KEY"):
        Settings(
            environment=Environment.PRODUCTION,
            allowed_hosts=["api.example.com"],
            jwt_signing_key=SecretStr("short"),
        )
    with pytest.raises(ValueError, match="REFRESH_COOKIE_SECURE"):
        Settings(
            environment=Environment.PRODUCTION,
            allowed_hosts=["api.example.com"],
            jwt_signing_key=SecretStr("strong-production-secret-key-at-least-32-chars!!"),
            refresh_cookie_secure=False,
        )
    with pytest.raises(ValueError, match="none"):
        _auth_settings(jwt_allowed_algorithms=["HS256", "none"])


def test_csrf_origin_validation() -> None:
    settings = _auth_settings()

    def _req(headers: list[tuple[bytes, bytes]], cookies: str = "") -> Request:
        hdrs = list(headers)
        if cookies:
            hdrs.append((b"cookie", cookies.encode("latin-1")))
        return Request({"type": "http", "method": "POST", "path": "/x", "headers": hdrs})

    verify_csrf_origin(_req([(b"origin", b"https://app.example.test")]), settings)
    verify_csrf_origin(_req([(b"referer", b"https://app.example.test/settings")]), settings)

    with pytest.raises(ForbiddenError):
        verify_csrf_origin(_req([(b"origin", b"https://evil.example")]), settings)
    with pytest.raises(ForbiddenError):
        verify_csrf_origin(_req([(b"referer", b"https://evil.example/x")]), settings)
    with pytest.raises(ForbiddenError):
        verify_csrf_origin(_req([], cookies="ev_masre_refresh=abc"), settings)


async def test_redis_rate_limiter_enforces_and_fails_closed() -> None:
    settings = _auth_settings(auth_rate_limit_fail_closed=True)
    calls: dict[str, int] = {}

    class FakeEvalRedis:
        async def eval(self, _script: str, _numkeys: int, key: str, window: int) -> list[int]:
            calls[key] = calls.get(key, 0) + 1
            return [calls[key], window]

    redis = FakeEvalRedis()
    await enforce_rate_limit(redis, settings, action="login", identifier="a@b.test", limit=2)
    await enforce_rate_limit(redis, settings, action="login", identifier="a@b.test", limit=2)
    with pytest.raises(TooManyRequestsError) as exc_info:
        await enforce_rate_limit(redis, settings, action="login", identifier="a@b.test", limit=2)
    assert exc_info.value.headers["Retry-After"] == str(settings.auth_rate_limit_window_seconds)

    class BrokenRedis:
        async def eval(self, *_args: Any) -> Any:
            raise ConnectionError("redis down")

    with pytest.raises(DependencyUnavailableError):
        await enforce_rate_limit(
            BrokenRedis(), settings, action="login", identifier="a@b.test", limit=2
        )
