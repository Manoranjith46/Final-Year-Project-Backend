"""Authentication service: registration, login, refresh rotation, logout, recovery."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from ev_masre_core.auth.notifications import PasswordResetNotifier
from ev_masre_core.auth.passwords import (
    hash_password,
    needs_rehash,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)
from ev_masre_core.auth.tokens import (
    create_access_token,
    digest_token,
    generate_opaque_token,
)
from ev_masre_core.config.settings import Settings
from ev_masre_core.persistence.enums import AuditOutcome
from ev_masre_core.persistence.models.identity import PasswordResetToken, User, UserSession
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.context import get_correlation_id, get_request_id
from ev_masre_core.shared.errors import ConflictError, UnauthorizedError, ValidationAppError


def normalize_email(raw_email: str) -> str:
    """Normalize and validate an email address."""
    cleaned = raw_email.strip().lower()
    if "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@"):
        raise ValidationAppError("Invalid email address.", code="invalid_email")
    local, _, domain = cleaned.partition("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValidationAppError("Invalid email address.", code="invalid_email")
    return cleaned


def _audit(
    *,
    action: str,
    outcome: AuditOutcome,
    actor_id: UUID | None,
    resource_type: str = "user",
    resource_id: UUID | None = None,
    metadata: dict[str, object] | None = None,
) -> AuditEvent:
    req_id = get_request_id()
    return AuditEvent(
        workspace_id=None,
        actor_type="user" if actor_id else "anonymous",
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        request_id=req_id,
        correlation_id=get_correlation_id() or req_id or uuid4().hex,
        outcome=outcome.value,
        event_metadata=metadata or {},
        occurred_at=datetime.now(tz=UTC),
    )


class AuthService:
    """Coordinates all Phase 4 authentication and session-lifecycle use cases."""

    def __init__(self, settings: Settings, notifier: PasswordResetNotifier) -> None:
        """Initialize service with validated settings and reset notifier port."""
        self._settings = settings
        self._notifier = notifier

    async def register(
        self,
        uow: UnitOfWork,
        *,
        email: str,
        password: str,
        full_name: str,
    ) -> User:
        """Register a standard non-privileged user account transactionally."""
        if not self._settings.auth_public_registration_enabled:
            raise ValidationAppError(
                "Public registration is disabled.",
                code="registration_disabled",
                status_code=403,
            )
        normalized = normalize_email(email)
        validate_password_policy(
            password,
            min_length=self._settings.password_min_length,
            max_length=self._settings.password_max_length,
        )
        pw_hash = await hash_password(password)
        user = User(
            email=normalized,
            password_hash=pw_hash,
            full_name=full_name.strip(),
            is_active=True,
        )
        try:
            await uow.users.add(user)
        except ConflictError as exc:
            raise ConflictError(
                "Unable to complete registration with the provided email.",
                code="account_conflict",
            ) from exc

        await uow.audit.append(
            _audit(action="auth.register", outcome=AuditOutcome.SUCCESS, actor_id=user.id)
        )
        await uow.commit()
        return user

    async def login(
        self,
        uow: UnitOfWork,
        *,
        email: str,
        password: str,
        ip_addr: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[User, str, datetime, str]:
        """Authenticate credentials, create session, and issue access + refresh tokens."""
        normalized = normalize_email(email)
        user = await uow.users.get_by_email(normalized)
        if user is None:
            await verify_dummy_password(password)
            await uow.audit.append(
                _audit(action="auth.login", outcome=AuditOutcome.DENIED, actor_id=None)
            )
            await uow.commit()
            raise UnauthorizedError("Invalid email or password.", code="invalid_credentials")

        valid = await verify_password(user.password_hash, password)
        if not valid or not user.is_active:
            await uow.audit.append(
                _audit(
                    action="auth.login",
                    outcome=AuditOutcome.DENIED,
                    actor_id=user.id,
                    metadata={"reason": "inactive" if valid else "bad_password"},
                )
            )
            await uow.commit()
            raise UnauthorizedError("Invalid email or password.", code="invalid_credentials")

        now = datetime.now(tz=UTC)
        if needs_rehash(user.password_hash):
            user.password_hash = await hash_password(password)
        user.last_login_at = now

        raw_refresh = generate_opaque_token(32)
        session_row = UserSession(
            user_id=user.id,
            refresh_token_digest=digest_token(raw_refresh),
            family_id=uuid4(),
            expires_at=now + timedelta(days=self._settings.refresh_token_expire_days),
            ip_addr=ip_addr,
            user_agent=user_agent[:512] if user_agent else None,
        )
        await uow.sessions.add(session_row)
        access_token, access_exp = create_access_token(
            self._settings,
            user_id=user.id,
            session_id=session_row.id,
            now=now,
        )
        await uow.audit.append(
            _audit(
                action="auth.login",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                resource_type="session",
                resource_id=session_row.id,
            )
        )
        await uow.commit()
        return user, access_token, access_exp, raw_refresh

    async def refresh(
        self,
        uow: UnitOfWork,
        *,
        raw_refresh_token: str | None,
        ip_addr: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[User, str, datetime, str]:
        """Rotate refresh token atomically with replay detection & family revocation."""
        if not raw_refresh_token:
            raise UnauthorizedError("Refresh token is required.", code="missing_refresh_token")

        now = datetime.now(tz=UTC)
        token_digest = digest_token(raw_refresh_token)
        session_row = await uow.sessions.get_by_digest_for_update(token_digest)
        if session_row is None:
            raise UnauthorizedError("Invalid refresh token.", code="invalid_refresh_token")

        # Replay detection: previously consumed/revoked token revokes entire family.
        if session_row.revoked_at is not None:
            await uow.sessions.revoke_family(family_id=session_row.family_id, revoked_at=now)
            await uow.audit.append(
                _audit(
                    action="auth.refresh.replay_detected",
                    outcome=AuditOutcome.DENIED,
                    actor_id=session_row.user_id,
                    resource_type="session",
                    resource_id=session_row.id,
                    metadata={"family_id": str(session_row.family_id)},
                )
            )
            await uow.commit()
            raise UnauthorizedError("Refresh token reuse detected.", code="refresh_token_reused")

        if session_row.expires_at <= now:
            session_row.revoked_at = now
            await uow.commit()
            raise UnauthorizedError("Refresh token has expired.", code="refresh_token_expired")

        user = await uow.users.get_by_id(session_row.user_id)
        if user is None or not user.is_active:
            await uow.sessions.revoke_family(family_id=session_row.family_id, revoked_at=now)
            await uow.commit()
            raise UnauthorizedError("Account is disabled.", code="account_disabled")

        # Rotate atomically: revoke old token and issue new session in same family.
        session_row.revoked_at = now
        new_raw_refresh = generate_opaque_token(32)
        new_session = UserSession(
            user_id=user.id,
            refresh_token_digest=digest_token(new_raw_refresh),
            family_id=session_row.family_id,
            expires_at=now + timedelta(days=self._settings.refresh_token_expire_days),
            ip_addr=ip_addr,
            user_agent=user_agent[:512] if user_agent else None,
        )
        await uow.sessions.add(new_session)
        access_token, access_exp = create_access_token(
            self._settings,
            user_id=user.id,
            session_id=new_session.id,
            now=now,
        )
        await uow.audit.append(
            _audit(
                action="auth.refresh",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                resource_type="session",
                resource_id=new_session.id,
            )
        )
        await uow.commit()
        return user, access_token, access_exp, new_raw_refresh

    async def logout(
        self,
        uow: UnitOfWork,
        *,
        raw_refresh_token: str | None,
    ) -> None:
        """Revoke the current refresh session family safely and idempotently."""
        if not raw_refresh_token:
            return
        now = datetime.now(tz=UTC)
        session_row = await uow.sessions.get_by_digest_for_update(digest_token(raw_refresh_token))
        if session_row is None:
            return
        await uow.sessions.revoke_family(family_id=session_row.family_id, revoked_at=now)
        await uow.audit.append(
            _audit(
                action="auth.logout",
                outcome=AuditOutcome.SUCCESS,
                actor_id=session_row.user_id,
                resource_type="session",
                resource_id=session_row.id,
            )
        )
        await uow.commit()

    async def request_password_reset(self, uow: UnitOfWork, *, email: str) -> None:
        """Generate and store a hashed single-use reset token without enumeration."""
        normalized = normalize_email(email)
        user = await uow.users.get_by_email(normalized)
        raw_token: str | None = None
        if user is not None and user.is_active:
            now = datetime.now(tz=UTC)
            raw_token = generate_opaque_token(32)
            row = PasswordResetToken(
                user_id=user.id,
                token_digest=digest_token(raw_token),
                expires_at=now + timedelta(minutes=self._settings.password_reset_expire_minutes),
            )
            await uow.password_resets.add(row)
            await uow.audit.append(
                _audit(
                    action="auth.password_reset.request",
                    outcome=AuditOutcome.SUCCESS,
                    actor_id=user.id,
                )
            )
            await uow.commit()
        if raw_token is not None:
            await self._notifier.send_reset_token(
                email=normalized,
                token=raw_token,
                expires_minutes=self._settings.password_reset_expire_minutes,
            )

    async def confirm_password_reset(
        self,
        uow: UnitOfWork,
        *,
        raw_token: str,
        new_password: str,
    ) -> None:
        """Consume reset token atomically, update password, and revoke all sessions."""
        validate_password_policy(
            new_password,
            min_length=self._settings.password_min_length,
            max_length=self._settings.password_max_length,
        )
        now = datetime.now(tz=UTC)
        token_row = await uow.password_resets.get_by_digest_for_update(digest_token(raw_token))
        if token_row is None or token_row.consumed_at is not None or token_row.expires_at <= now:
            raise UnauthorizedError(
                "Invalid or expired password reset token.",
                code="invalid_reset_token",
            )
        user = await uow.users.get_by_id(token_row.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError(
                "Invalid or expired password reset token.",
                code="invalid_reset_token",
            )
        token_row.consumed_at = now
        user.password_hash = await hash_password(new_password)
        await uow.sessions.revoke_all_for_user(user_id=user.id, revoked_at=now)
        await uow.audit.append(
            _audit(
                action="auth.password_reset.confirm",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
            )
        )
        await uow.commit()
