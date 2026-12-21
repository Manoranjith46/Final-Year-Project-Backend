"""Centralized structured logging with UTC timestamps and secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, TextIO

from ev_masre_core.config.settings import LogFormat, Settings
from ev_masre_core.shared.context import get_correlation_id, get_request_id

LOGGER_ROOT_NAME = "ev_masre_core"
_HANDLER_TAG = "_ev_masre_core_handler"

_SENSITIVE_KEY_PARTS = (
    "authorization",
    "cookie",
    "set-cookie",
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "credential",
    "database_url",
    "redis_url",
    "dsn",
    "body",
    "payload",
    "private_key",
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(basic\s+)[A-Za-z0-9+/=]+"), r"\1[REDACTED]"),
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:/\s@]*:)([^@\s]+)(@)"), r"\1[REDACTED]\3"),
    (re.compile(r"\b(?:sk|gsk|ghp|gho|glpat)[-_][A-Za-z0-9_\-]{12,}\b"), "[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[REDACTED]"),
    (
        re.compile(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key|refresh[_-]?token)"
            r"(\s*[=:]\s*)([^\s,;\"']+)"
        ),
        r"\1\2[REDACTED]",
    ),
)

_EXTRA_FIELDS = (
    "method",
    "route",
    "path",
    "status_code",
    "duration_ms",
    "event",
    "dependency",
    "error_code",
)


def scrub_secrets(text: str) -> str:
    """Scrub credential-like substrings from free-form text.

    Args:
        text: Input string potentially containing secrets or URL passwords.

    Returns:
        Redacted string safe for logs and error responses.
    """
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def _is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def redact_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive keys and credential patterns in a mapping."""
    sanitized: dict[str, Any] = {}
    for key, value in data.items():
        if _is_sensitive_key(str(key)):
            sanitized[str(key)] = "[REDACTED]"
        elif isinstance(value, Mapping):
            sanitized[str(key)] = redact_mapping(value)
        elif isinstance(value, list):
            sanitized[str(key)] = [
                redact_mapping(item)
                if isinstance(item, Mapping)
                else scrub_secrets(item)
                if isinstance(item, str)
                else item
                for item in value
            ]
        elif isinstance(value, str):
            sanitized[str(key)] = scrub_secrets(value)
        else:
            sanitized[str(key)] = value
    return sanitized


class RequestContextFilter(logging.Filter):
    """Attach active request/correlation IDs and service metadata to log records."""

    def __init__(self, *, app_name: str, environment: str) -> None:
        """Initialize context metadata filter."""
        super().__init__()
        self._app_name = app_name
        self._environment = environment

    def filter(self, record: logging.LogRecord) -> bool:
        """Inject context attributes onto ``record`` without overriding explicit values."""
        record.service = self._app_name
        record.environment = self._environment
        record.request_id = getattr(record, "request_id", None) or get_request_id()
        record.correlation_id = getattr(record, "correlation_id", None) or get_correlation_id()
        return True


def _format_base_payload(record: logging.LogRecord) -> dict[str, Any]:
    ts = datetime.fromtimestamp(record.created, tz=UTC).isoformat()
    payload: dict[str, Any] = {
        "timestamp": ts,
        "level": record.levelname,
        "logger": record.name,
        "service": getattr(record, "service", LOGGER_ROOT_NAME),
        "environment": getattr(record, "environment", "unknown"),
        "message": scrub_secrets(record.getMessage()),
        "request_id": getattr(record, "request_id", None),
        "correlation_id": getattr(record, "correlation_id", None),
    }
    for field in _EXTRA_FIELDS:
        if hasattr(record, field):
            val = getattr(record, field)
            if isinstance(val, str):
                payload[field] = scrub_secrets(val)
            else:
                payload[field] = val
    if hasattr(record, "fields") and isinstance(record.fields, Mapping):
        payload["fields"] = redact_mapping(record.fields)
    if record.exc_info and record.exc_info[0] is not None:
        payload["exception_type"] = record.exc_info[0].__name__
        if record.exc_info[1] is not None:
            payload["exception_message"] = scrub_secrets(str(record.exc_info[1]))
    return payload


class JsonLogFormatter(logging.Formatter):
    """Structured JSON formatter with UTC timestamps and secret scrubbing."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as a single-line redacted JSON object."""
        return json.dumps(_format_base_payload(record), default=str, ensure_ascii=True)


class TextLogFormatter(logging.Formatter):
    """Human-readable development formatter with UTC timestamps and redaction."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as a concise redacted text line."""
        payload = _format_base_payload(record)
        req_part = f" req={payload['request_id']}" if payload["request_id"] else ""
        corr_part = (
            f" corr={payload['correlation_id']}"
            if payload["correlation_id"] and payload["correlation_id"] != payload["request_id"]
            else ""
        )
        http_parts = []
        if "method" in payload and "path" in payload:
            http_parts.append(f"{payload['method']} {payload['path']}")
        if "status_code" in payload:
            http_parts.append(f"status={payload['status_code']}")
        if "duration_ms" in payload:
            http_parts.append(f"duration_ms={payload['duration_ms']}")
        suffix = f" ({' '.join(http_parts)})" if http_parts else ""
        exc_part = ""
        if "exception_type" in payload:
            exc_part = f" exc={payload['exception_type']}: {payload.get('exception_message', '')}"
        return (
            f"{payload['timestamp']} {payload['level']:<8} [{payload['environment']}] "
            f"{payload['logger']}{req_part}{corr_part} - {payload['message']}{suffix}{exc_part}"
        )


def configure_logging(
    settings: Settings,
    *,
    stream: TextIO | None = None,
) -> logging.Logger:
    """Configure the ``ev_masre_core`` logger without creating duplicate handlers.

    Args:
        settings: Active validated :class:`Settings`.
        stream: Optional output stream (defaults to ``sys.stdout``).

    Returns:
        Configured root package logger.
    """
    logger = logging.getLogger(LOGGER_ROOT_NAME)
    logger.setLevel(getattr(logging, settings.log_level, logging.INFO))
    logger.propagate = False

    # Replace any previously attached package handler to prevent duplicates.
    for existing in list(logger.handlers):
        if getattr(existing, _HANDLER_TAG, False):
            logger.removeHandler(existing)

    handler = logging.StreamHandler(stream or sys.stdout)
    setattr(handler, _HANDLER_TAG, True)
    handler.setFormatter(
        JsonLogFormatter() if settings.log_format is LogFormat.JSON else TextLogFormatter()
    )
    handler.addFilter(
        RequestContextFilter(
            app_name=settings.app_name,
            environment=settings.environment.value,
        )
    )
    logger.addHandler(handler)
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a child logger under the ``ev_masre_core`` hierarchy."""
    if not name:
        return logging.getLogger(LOGGER_ROOT_NAME)
    if name.startswith(LOGGER_ROOT_NAME):
        return logging.getLogger(name)
    return logging.getLogger(f"{LOGGER_ROOT_NAME}.{name}")
