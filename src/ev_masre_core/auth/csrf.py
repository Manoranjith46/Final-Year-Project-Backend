"""Origin-based CSRF defense for cookie-authenticated state-changing endpoints."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from ev_masre_core.config.settings import Settings
from ev_masre_core.shared.errors import ForbiddenError


def _origin_from_referer(referer: str) -> str | None:
    parsed = urlsplit(referer)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def verify_csrf_origin(request: Request, settings: Settings) -> None:
    """Reject cookie-authenticated mutations from untrusted browser origins.

    Raises:
        ForbiddenError: When ``Origin`` or ``Referer`` is missing or disallowed.
    """
    if not settings.csrf_enforce_origin:
        return
    if not settings.cors_allowed_origins:
        return

    allowed = {o.rstrip("/").lower() for o in settings.cors_allowed_origins}
    origin = request.headers.get("origin")
    if origin:
        if origin.rstrip("/").lower() not in allowed:
            raise ForbiddenError("Cross-origin request rejected.", code="csrf_origin_rejected")
        return

    referer = request.headers.get("referer")
    if referer:
        ref_origin = _origin_from_referer(referer)
        if ref_origin is None or ref_origin not in allowed:
            raise ForbiddenError("Cross-origin referer rejected.", code="csrf_origin_rejected")
        return

    # Reject browser cookie requests lacking Origin/Referer when cookie is present.
    if settings.refresh_cookie_name in request.cookies:
        raise ForbiddenError(
            "Origin header required for cookie-authenticated request.",
            code="csrf_origin_missing",
        )
