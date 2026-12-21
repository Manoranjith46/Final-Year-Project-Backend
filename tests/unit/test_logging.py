"""Unit tests for structured logging, context propagation, and secret redaction."""

from __future__ import annotations

import asyncio
import io
import json
import logging

from ev_masre_core.config import Environment, LogFormat, Settings
from ev_masre_core.observability import (
    configure_logging,
    get_logger,
    redact_mapping,
    scrub_secrets,
)
from ev_masre_core.shared.context import reset_request_context, set_request_context


def test_scrub_secrets_redacts_common_patterns() -> None:
    sample = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig "
        "db=postgresql+asyncpg://admin:SuperDbSecret@pg:5432/ev "
        "redis=redis://:RedisPass123@redis:6379/0 "
        "key=gsk_1234567890abcdefghij password=MyPlainPassword api_key=sk-1234567890abcdef"
    )
    cleaned = scrub_secrets(sample)
    for leaked in (
        "eyJhbGciOiJIUzI1NiJ9.payload.sig",
        "SuperDbSecret",
        "RedisPass123",
        "gsk_1234567890abcdefghij",
        "MyPlainPassword",
        "sk-1234567890abcdef",
    ):
        assert leaked not in cleaned
    assert "[REDACTED]" in cleaned


def test_redact_mapping_recursive() -> None:
    raw = {
        "authorization": "Bearer abc.def.ghi",
        "nested": {
            "refresh_token": "tok_secret_value",
            "database_url": "postgresql://u:p@h/db",
            "safe_key": "ok",
        },
        "items": [{"password": "pw"}, "token=secretvalue123", 42],
        "request_body": {"email": "a@b.com"},
    }
    redacted = redact_mapping(raw)
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["nested"]["refresh_token"] == "[REDACTED]"
    assert redacted["nested"]["database_url"] == "[REDACTED]"
    assert redacted["nested"]["safe_key"] == "ok"
    assert redacted["items"][0]["password"] == "[REDACTED]"
    assert "secretvalue123" not in redacted["items"][1]
    assert redacted["items"][2] == 42
    assert redacted["request_body"] == "[REDACTED]"


def test_json_and_text_logging_and_no_duplicate_handlers() -> None:
    stream = io.StringIO()
    json_settings = Settings(
        environment=Environment.TEST,
        log_level="INFO",
        log_format=LogFormat.JSON,
    )
    logger = configure_logging(json_settings, stream=stream)
    configure_logging(json_settings, stream=stream)
    package_handlers = [h for h in logger.handlers if getattr(h, "_ev_masre_core_handler", False)]
    assert len(package_handlers) == 1

    tokens = set_request_context(request_id="req-123", correlation_id="corr-456")
    try:
        child = get_logger("test.module")
        child.info(
            "Connected using password=DoNotLogThis",
            extra={
                "method": "GET",
                "path": "/api/v1/system/health",
                "status_code": 200,
                "duration_ms": 1.25,
                "fields": {"authorization": "Bearer secret"},
            },
        )
    finally:
        reset_request_context(tokens)

    line = stream.getvalue().strip()
    payload = json.loads(line)
    assert payload["request_id"] == "req-123"
    assert payload["correlation_id"] == "corr-456"
    assert payload["environment"] == "test"
    assert payload["status_code"] == 200
    assert "DoNotLogThis" not in line
    assert "Bearer secret" not in line
    assert payload["fields"]["authorization"] == "[REDACTED]"

    # Switch to human-readable text format and confirm exception redaction.
    text_stream = io.StringIO()
    text_settings = Settings(
        environment=Environment.DEVELOPMENT,
        log_level="DEBUG",
        log_format=LogFormat.TEXT,
    )
    configure_logging(text_settings, stream=text_stream)
    try:
        raise RuntimeError("failed connecting to redis://:SecretPwd@localhost:6379/0")
    except RuntimeError:
        get_logger("ev_masre_core.sub").error(
            "Probe failed",
            exc_info=True,
            extra={"method": "GET", "path": "/x", "status_code": 503, "duration_ms": 2.0},
        )
    output = text_stream.getvalue()
    assert "[development]" in output
    assert "SecretPwd" not in output
    assert "RuntimeError" in output
    assert get_logger().name == logging.getLogger("ev_masre_core").name


async def test_concurrent_request_context_isolation() -> None:
    stream = io.StringIO()
    settings = Settings(environment=Environment.TEST, log_level="INFO", log_format=LogFormat.JSON)
    configure_logging(settings, stream=stream)
    logger = get_logger("concurrency")

    async def worker(idx: int) -> None:
        tokens = set_request_context(request_id=f"req-{idx}", correlation_id=f"corr-{idx}")
        try:
            await asyncio.sleep(0.01 * (3 - idx))
            logger.info("task-done", extra={"event": f"e-{idx}"})
        finally:
            reset_request_context(tokens)

    await asyncio.gather(worker(0), worker(1), worker(2))
    records = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    assert len(records) == 3
    for rec in records:
        idx = rec["event"].split("-")[1]
        assert rec["request_id"] == f"req-{idx}"
        assert rec["correlation_id"] == f"corr-{idx}"
