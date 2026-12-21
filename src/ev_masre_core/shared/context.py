"""Async-safe request and correlation identifier context propagation."""

from __future__ import annotations

from contextvars import ContextVar, Token

_request_id_var: ContextVar[str | None] = ContextVar("ev_masre_request_id", default=None)
_correlation_id_var: ContextVar[str | None] = ContextVar("ev_masre_correlation_id", default=None)


def get_request_id() -> str | None:
    """Return the active request ID for the current execution context."""
    return _request_id_var.get()


def get_correlation_id() -> str | None:
    """Return the active correlation ID for the current execution context."""
    return _correlation_id_var.get()


def set_request_context(
    *,
    request_id: str,
    correlation_id: str | None = None,
) -> tuple[Token[str | None], Token[str | None]]:
    """Bind request and correlation IDs to the current context.

    Returns:
        Token pair to pass to :func:`reset_request_context` in a ``finally`` block.
    """
    req_token = _request_id_var.set(request_id)
    corr_token = _correlation_id_var.set(correlation_id or request_id)
    return req_token, corr_token


def reset_request_context(tokens: tuple[Token[str | None], Token[str | None]]) -> None:
    """Restore previous request and correlation ID context values."""
    req_token, corr_token = tokens
    _request_id_var.reset(req_token)
    _correlation_id_var.reset(corr_token)


def clear_request_context() -> None:
    """Explicitly clear context identifiers (primarily for tests)."""
    _request_id_var.set(None)
    _correlation_id_var.set(None)
