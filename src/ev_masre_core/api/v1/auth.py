"""Authentication REST endpoints (``/api/v1/auth``)."""

from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session, get_redis_manager, get_settings
from ev_masre_core.auth.cookies import clear_refresh_cookie, set_refresh_cookie
from ev_masre_core.auth.csrf import verify_csrf_origin
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.notifications import PasswordResetNotifier
from ev_masre_core.auth.rate_limit import enforce_rate_limit
from ev_masre_core.auth.schemas import (
    LoginRequest,
    MessageResponse,
    PasswordResetConfirmBody,
    PasswordResetRequestBody,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from ev_masre_core.auth.service import AuthService
from ev_masre_core.cache.redis import RedisManager
from ev_masre_core.config.settings import Settings
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.unit_of_work import UnitOfWork

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


def _get_auth_service(request: Request, settings: Settings = Depends(get_settings)) -> AuthService:  # noqa: B008
    notifier = cast(PasswordResetNotifier, request.app.state.password_reset_notifier)
    return AuthService(settings, notifier)


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> UserResponse:
    """Register a standard non-privileged user account."""
    await enforce_rate_limit(
        redis.client,
        settings,
        action="register",
        identifier=_client_ip(request),
        limit=settings.auth_rate_limit_register_max,
    )
    user = await service.register(
        UnitOfWork(session),
        email=body.email,
        password=body.password,
        full_name=body.full_name,
    )
    return UserResponse.model_validate(user)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> TokenResponse:
    """Authenticate credentials and issue access JWT + HttpOnly refresh cookie."""
    await enforce_rate_limit(
        redis.client,
        settings,
        action="login",
        identifier=f"{_client_ip(request)}:{body.email.strip().lower()}",
        limit=settings.auth_rate_limit_login_max,
    )
    user, access_token, access_exp, raw_refresh = await service.login(
        UnitOfWork(session),
        email=body.email,
        password=body.password,
        ip_addr=request.client.host if request.client is not None else None,
        user_agent=request.headers.get("user-agent"),
    )
    set_refresh_cookie(response, settings, raw_refresh)
    return TokenResponse(
        access_token=access_token,
        expires_at=access_exp,
        user=UserResponse.model_validate(user),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> TokenResponse:
    """Rotate refresh token from HttpOnly cookie with replay detection."""
    verify_csrf_origin(request, settings)
    await enforce_rate_limit(
        redis.client,
        settings,
        action="refresh",
        identifier=_client_ip(request),
        limit=settings.auth_rate_limit_refresh_max,
    )
    raw_cookie = request.cookies.get(settings.refresh_cookie_name)
    user, access_token, access_exp, new_refresh = await service.refresh(
        UnitOfWork(session),
        raw_refresh_token=raw_cookie,
        ip_addr=request.client.host if request.client is not None else None,
        user_agent=request.headers.get("user-agent"),
    )
    set_refresh_cookie(response, settings, new_refresh)
    return TokenResponse(
        access_token=access_token,
        expires_at=access_exp,
        user=UserResponse.model_validate(user),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> None:
    """Revoke active session family and clear the HttpOnly refresh cookie."""
    verify_csrf_origin(request, settings)
    raw_cookie = request.cookies.get(settings.refresh_cookie_name)
    await service.logout(UnitOfWork(session), raw_refresh_token=raw_cookie)
    clear_refresh_cookie(response, settings)


@router.get("/me", response_model=UserResponse)
async def me(current_user: User = Depends(get_current_user)) -> UserResponse:  # noqa: B008
    """Return the authenticated caller's safe profile."""
    return UserResponse.model_validate(current_user)


@router.post("/password-reset/request", response_model=MessageResponse)
async def password_reset_request(
    body: PasswordResetRequestBody,
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> MessageResponse:
    """Accept a password recovery request without disclosing account existence."""
    await enforce_rate_limit(
        redis.client,
        settings,
        action="reset_request",
        identifier=f"{_client_ip(request)}:{body.email.strip().lower()}",
        limit=settings.auth_rate_limit_reset_max,
    )
    await service.request_password_reset(UnitOfWork(session), email=body.email)
    return MessageResponse(
        message="If an active account matches that email, a reset link will be sent."
    )


@router.post("/password-reset/confirm", response_model=MessageResponse)
async def password_reset_confirm(
    body: PasswordResetConfirmBody,
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    redis: RedisManager = Depends(get_redis_manager),  # noqa: B008
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> MessageResponse:
    """Consume a single-use password reset token and revoke all active sessions."""
    await enforce_rate_limit(
        redis.client,
        settings,
        action="reset_confirm",
        identifier=_client_ip(request),
        limit=settings.auth_rate_limit_reset_max,
    )
    await service.confirm_password_reset(
        UnitOfWork(session),
        raw_token=body.token,
        new_password=body.new_password,
    )
    return MessageResponse(message="Password updated successfully. Please sign in again.")
