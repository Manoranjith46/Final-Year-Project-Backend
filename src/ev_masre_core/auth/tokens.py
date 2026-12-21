"""JWT access token issuance/verification and opaque token digest helpers."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt

from ev_masre_core.config.settings import Settings
from ev_masre_core.shared.errors import UnauthorizedError

ACCESS_TOKEN_TYPE = "access"  # noqa: S105


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    """Validated claims extracted from a verified JWT access token."""

    user_id: UUID
    session_id: UUID
    jti: str
    issued_at: datetime
    expires_at: datetime


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a cryptographically secure URL-safe random token (>=256 bits)."""
    return secrets.token_urlsafe(nbytes)


def digest_token(raw_token: str) -> str:
    """Compute a deterministic SHA-256 hex digest for storing high-entropy tokens."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    settings: Settings,
    *,
    user_id: UUID,
    session_id: UUID,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Sign a short-lived JWT access token containing minimal identity claims only."""
    issued = now or datetime.now(tz=UTC)
    expires = issued + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "typ": ACCESS_TOKEN_TYPE,
        "jti": uuid4().hex,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
    }
    encoded: str = jwt.encode(
        payload,
        settings.jwt_signing_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return encoded, expires


def verify_access_token(settings: Settings, token: str) -> AccessTokenClaims:
    """Verify JWT signature, explicit algorithm allowlist, issuer, audience, and type.

    Raises:
        UnauthorizedError: If the token is malformed, expired, unsigned, or invalid.
    """
    if not token or not token.strip():
        raise UnauthorizedError("Missing access token.", code="invalid_token")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Malformed access token.", code="invalid_token") from exc

    alg = str(header.get("alg", "")).upper()
    allowed = {a.upper() for a in settings.jwt_allowed_algorithms if a.upper() != "NONE"}
    if not alg or alg not in allowed:
        raise UnauthorizedError("Unsupported token algorithm.", code="invalid_token")

    try:
        decoded: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_signing_key.get_secret_value(),
            algorithms=sorted(allowed),
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["sub", "sid", "typ", "jti", "iss", "aud", "iat", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token has expired.", code="token_expired") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid access token.", code="invalid_token") from exc

    if decoded.get("typ") != ACCESS_TOKEN_TYPE:
        raise UnauthorizedError("Invalid token type.", code="invalid_token_type")

    try:
        user_id = UUID(str(decoded["sub"]))
        session_id = UUID(str(decoded["sid"]))
        jti = str(decoded["jti"])
        iat = datetime.fromtimestamp(int(decoded["iat"]), tz=UTC)
        exp = datetime.fromtimestamp(int(decoded["exp"]), tz=UTC)
    except (ValueError, TypeError) as exc:
        raise UnauthorizedError("Malformed token claims.", code="invalid_token") from exc

    return AccessTokenClaims(
        user_id=user_id,
        session_id=session_id,
        jti=jti,
        issued_at=iat,
        expires_at=exp,
    )
