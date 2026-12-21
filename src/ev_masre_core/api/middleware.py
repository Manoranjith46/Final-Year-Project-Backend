"""Security, request-tracking, access logging, and request-size middleware."""

from __future__ import annotations

import re
import time
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ev_masre_core.api.error_handlers import build_error_response
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.observability.logging import get_logger
from ev_masre_core.shared.context import (
    reset_request_context,
    set_request_context,
)

_logger = get_logger("api.access")

_MAX_REQUEST_ID_LENGTH = 128
_SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._\-]+$")


def _normalize_incoming_id(raw_value: str | None) -> str:
    """Validate and bound an incoming request/correlation ID or generate one."""
    if raw_value is None:
        return uuid4().hex
    cleaned = raw_value.strip()
    if (
        not cleaned
        or len(cleaned) > _MAX_REQUEST_ID_LENGTH
        or not _SAFE_ID_PATTERN.fullmatch(cleaned)
    ):
        return uuid4().hex
    return cleaned


def _get_header_value(scope: Scope, name: bytes) -> str | None:
    target = name.lower()
    for header_name, header_value in scope.get("headers", []):
        if header_name.lower() == target:
            try:
                decoded: str = bytes(header_value).decode("latin-1")
                return decoded
            except UnicodeDecodeError:
                return None
    return None


def _security_headers(is_production: bool) -> list[tuple[bytes, bytes]]:
    headers: list[tuple[bytes, bytes]] = [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"no-referrer"),
        (b"cache-control", b"no-store"),
        (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
    ]
    if is_production:
        headers.append(
            (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
        )
    return headers


class _PayloadTooLargeError(Exception):
    """Internal control-flow signal raised when streamed body exceeds limit."""


class RequestSizeLimitMiddleware:
    """Enforce bounded HTTP request body sizes for both Content-Length and streams."""

    def __init__(self, app: ASGIApp, *, max_request_size_bytes: int) -> None:
        """Initialize the middleware with a strict byte cap."""
        self.app = app
        self._max_bytes = max_request_size_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Validate ``Content-Length`` header and track received stream bytes."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        content_length_raw = _get_header_value(scope, b"content-length")
        if content_length_raw is not None:
            try:
                declared_length = int(content_length_raw.strip())
            except ValueError:
                resp = build_error_response(
                    status_code=400,
                    code="invalid_content_length",
                    message="Invalid Content-Length header.",
                )
                await resp(scope, receive, send)
                return
            if declared_length < 0:
                resp = build_error_response(
                    status_code=400,
                    code="invalid_content_length",
                    message="Invalid Content-Length header.",
                )
                await resp(scope, receive, send)
                return
            if declared_length > self._max_bytes:
                resp = build_error_response(
                    status_code=413,
                    code="request_too_large",
                    message=f"Request body exceeds maximum size of {self._max_bytes} bytes.",
                )
                await resp(scope, receive, send)
                return

        bytes_received = 0
        response_started = False

        async def guarded_receive() -> Message:
            nonlocal bytes_received
            message = await receive()
            if message.get("type") == "http.request":
                body = message.get("body", b"")
                bytes_received += len(body)
                if bytes_received > self._max_bytes:
                    raise _PayloadTooLargeError()
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, tracking_send)
        except _PayloadTooLargeError:
            if not response_started:
                resp = build_error_response(
                    status_code=413,
                    code="request_too_large",
                    message=f"Request body exceeds maximum size of {self._max_bytes} bytes.",
                )
                await resp(scope, receive, send)


class RequestContextAndAccessLogMiddleware:
    """Propagate request/correlation IDs, security headers, and access logs."""

    def __init__(self, app: ASGIApp, *, is_production: bool) -> None:
        """Initialize the middleware."""
        self.app = app
        self._sec_headers = _security_headers(is_production)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Wrap HTTP requests with bounded IDs, headers, and safe access logs."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _normalize_incoming_id(_get_header_value(scope, b"x-request-id"))
        raw_corr = _get_header_value(scope, b"x-correlation-id")
        correlation_id = _normalize_incoming_id(raw_corr) if raw_corr is not None else request_id

        tokens = set_request_context(request_id=request_id, correlation_id=correlation_id)
        start = time.perf_counter()
        status_code = 500
        method = str(scope.get("method", ""))
        path = str(scope.get("path", ""))

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                existing_names = {k.lower() for k, _ in raw_headers}
                if b"x-request-id" not in existing_names:
                    raw_headers.append((b"x-request-id", request_id.encode("ascii")))
                if b"x-correlation-id" not in existing_names:
                    raw_headers.append((b"x-correlation-id", correlation_id.encode("ascii")))
                for hdr_name, hdr_val in self._sec_headers:
                    if hdr_name not in existing_names:
                        raw_headers.append((hdr_name, hdr_val))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            _logger.error(
                "Unhandled exception escaped route handler.",
                exc_info=(type(exc), exc, exc.__traceback__),
                extra={
                    "method": method,
                    "path": path,
                    "status_code": 500,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                },
            )
            resp = build_error_response(
                status_code=500,
                code="internal_error",
                message="An internal server error occurred.",
            )
            await resp(scope, receive, send_with_headers)
        else:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            route_obj: Any = scope.get("route")
            route_path = getattr(route_obj, "path", path)
            _logger.info(
                "HTTP request completed.",
                extra={
                    "method": method,
                    "route": route_path,
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
        finally:
            reset_request_context(tokens)


def register_middleware(app: FastAPI, settings: Settings) -> None:
    """Attach security, CORS, request-size, and request-context middleware.

    Note: Starlette executes the last-added middleware outermost.
    """
    # Innermost: request size protection (runs inside request ID context).
    app.add_middleware(
        RequestSizeLimitMiddleware,
        max_request_size_bytes=settings.max_request_size_bytes,
    )
    # Request ID, correlation ID, security headers, access logs.
    app.add_middleware(
        RequestContextAndAccessLogMiddleware,
        is_production=settings.environment is Environment.PRODUCTION,
    )
    # Environment-based CORS (wildcard + credentials rejected in Settings).
    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allowed_origins,
            allow_credentials=settings.cors_allow_credentials,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Correlation-ID"],
            expose_headers=["X-Request-ID", "X-Correlation-ID"],
        )
    # Outermost: reject unexpected Host headers.
    if settings.allowed_hosts:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=settings.allowed_hosts,
        )
