"""Centralized exception handlers emitting the normalized ErrorEnvelope."""

from __future__ import annotations

from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ev_masre_core.observability.logging import get_logger, scrub_secrets
from ev_masre_core.shared.context import get_correlation_id, get_request_id
from ev_masre_core.shared.errors import AppError
from ev_masre_core.shared.schemas import ErrorDetail, ErrorEnvelope

_logger = get_logger("api.errors")

_HTTP_CODE_MAP: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "request_too_large",
    422: "validation_error",
    429: "rate_limit_exceeded",
    500: "internal_error",
    502: "bad_gateway",
    503: "service_unavailable",
    504: "gateway_timeout",
}


def build_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Create a JSONResponse conforming to :class:`ErrorEnvelope`."""
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=scrub_secrets(message),
            details=details or {},
            request_id=get_request_id(),
            correlation_id=get_correlation_id(),
            timestamp=datetime.now(tz=UTC),
        )
    )
    response_headers = dict(headers) if headers else {}
    req_id = get_request_id()
    if req_id and "X-Request-ID" not in response_headers:
        response_headers["X-Request-ID"] = req_id
    corr_id = get_correlation_id()
    if corr_id and "X-Correlation-ID" not in response_headers:
        response_headers["X-Correlation-ID"] = corr_id
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(mode="json"),
        headers=response_headers,
    )


def _http_status_code_name(status_code: int) -> str:
    if status_code in _HTTP_CODE_MAP:
        return _HTTP_CODE_MAP[status_code]
    try:
        return HTTPStatus(status_code).name.lower()
    except ValueError:
        return "http_error"


def register_exception_handlers(app: FastAPI) -> None:
    """Register centralized exception handlers on ``app``."""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            _logger.warning(
                "Application error returned.",
                extra={"status_code": exc.status_code, "error_code": exc.code},
            )
        return build_error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        sanitized_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": scrub_secrets(str(err.get("msg", "Invalid value."))),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return build_error_response(
            status_code=422,
            code="validation_error",
            message="Request validation failed.",
            details={"errors": sanitized_errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        _request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        raw_detail = exc.detail
        if isinstance(raw_detail, str) and raw_detail.strip():
            message = raw_detail
        else:
            try:
                message = HTTPStatus(exc.status_code).phrase
            except ValueError:
                message = "HTTP error."
        preserved_headers = (
            {str(k): str(v) for k, v in exc.headers.items()} if exc.headers else None
        )
        return build_error_response(
            status_code=exc.status_code,
            code=_http_status_code_name(exc.status_code),
            message=message,
            headers=preserved_headers,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        _logger.error(
            "Unhandled internal server error.",
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={"status_code": 500, "error_code": "internal_error"},
        )
        return build_error_response(
            status_code=500,
            code="internal_error",
            message="An internal server error occurred.",
        )
