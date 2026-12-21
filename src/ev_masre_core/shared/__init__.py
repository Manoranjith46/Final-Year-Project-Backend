"""Shared primitives, request context, errors, and foundation schemas."""

from ev_masre_core.shared.context import (
    clear_request_context,
    get_correlation_id,
    get_request_id,
    reset_request_context,
    set_request_context,
)
from ev_masre_core.shared.errors import (
    AppError,
    ConflictError,
    DependencyUnavailableError,
    NotFoundError,
    RequestEntityTooLargeError,
    ValidationAppError,
)
from ev_masre_core.shared.schemas import (
    DependencyStatus,
    ErrorDetail,
    ErrorEnvelope,
    ReadinessResponse,
    SystemHealthResponse,
)

__all__ = [
    "AppError",
    "ConflictError",
    "DependencyStatus",
    "DependencyUnavailableError",
    "ErrorDetail",
    "ErrorEnvelope",
    "NotFoundError",
    "ReadinessResponse",
    "RequestEntityTooLargeError",
    "SystemHealthResponse",
    "ValidationAppError",
    "clear_request_context",
    "get_correlation_id",
    "get_request_id",
    "reset_request_context",
    "set_request_context",
]
