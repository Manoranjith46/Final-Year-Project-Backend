"""HttpOnly refresh-token cookie helpers with environment-aware security flags."""

from __future__ import annotations

from fastapi import Response

from ev_masre_core.config.settings import Settings


def set_refresh_cookie(response: Response, settings: Settings, raw_refresh_token: str) -> None:
    """Attach the refresh token as an HttpOnly cookie."""
    max_age = settings.refresh_token_expire_days * 86400
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw_refresh_token,
        max_age=max_age,
        path=settings.refresh_cookie_path,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,  # type: ignore[arg-type]
    )


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    """Clear the refresh token cookie consistently with its scope attributes."""
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=settings.refresh_cookie_path,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,  # type: ignore[arg-type]
    )
