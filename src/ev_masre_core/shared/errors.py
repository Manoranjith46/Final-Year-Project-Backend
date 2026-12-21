"""Normalized application exception hierarchy for EV-MASRE Core Backend."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base application exception carrying a stable code and HTTP status."""

    default_status_code: int = 500
    default_code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize the application error."""
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.status_code = status_code if status_code is not None else self.default_status_code
        self.details: dict[str, Any] = details if details is not None else {}
        self.headers: dict[str, str] = headers if headers is not None else {}


class ValidationAppError(AppError):
    """Raised for invalid client input or malformed domain parameters."""

    default_status_code = 400
    default_code = "validation_error"


class UnauthorizedError(AppError):
    """Raised when authentication is missing, invalid, expired, or revoked."""

    default_status_code = 401
    default_code = "unauthorized"


class ForbiddenError(AppError):
    """Raised when an authenticated caller lacks required role/permission."""

    default_status_code = 403
    default_code = "forbidden"


class NotFoundError(AppError):
    """Raised when a requested resource does not exist."""

    default_status_code = 404
    default_code = "not_found"


class ConflictError(AppError):
    """Raised on conflicting state or duplicate resource operations."""

    default_status_code = 409
    default_code = "conflict"


class RequestEntityTooLargeError(AppError):
    """Raised when an HTTP request body exceeds configured size bounds."""

    default_status_code = 413
    default_code = "request_too_large"


class TooManyRequestsError(AppError):
    """Raised when a client exceeds configured rate limits."""

    default_status_code = 429
    default_code = "rate_limit_exceeded"


class DependencyUnavailableError(AppError):
    """Raised when a required backing dependency (PostgreSQL/Redis) is unavailable."""

    default_status_code = 503
    default_code = "dependency_unavailable"
