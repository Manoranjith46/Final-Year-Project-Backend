"""HMAC-SHA256 webhook signature verification and replay-window validation."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime

from ev_masre_core.shared.errors import UnauthorizedError

MAX_WEBHOOK_SKEW_SECONDS = 300


def compute_webhook_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    """Compute canonical ``sha256=<hex>`` HMAC over ``<timestamp>.<raw_body>``."""
    signed_payload = f"{timestamp}.".encode() + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    *,
    secret: str,
    signature_header: str | None,
    timestamp_header: str | None,
    raw_body: bytes,
    now: datetime | None = None,
    max_skew_seconds: int = MAX_WEBHOOK_SKEW_SECONDS,
) -> None:
    """Verify HMAC-SHA256 signature in constant time and reject stale replays."""
    if not signature_header or not timestamp_header:
        raise UnauthorizedError(
            "Webhook signature and timestamp headers are required.",
            code="missing_webhook_signature",
        )
    try:
        ts_val = int(timestamp_header.strip())
    except ValueError as exc:
        raise UnauthorizedError(
            "Invalid webhook timestamp.", code="invalid_webhook_timestamp"
        ) from exc

    current_ts = int((now or datetime.now(tz=UTC)).timestamp())
    if abs(current_ts - ts_val) > max_skew_seconds:
        raise UnauthorizedError(
            "Webhook timestamp outside allowed replay window.",
            code="webhook_replay_rejected",
        )

    expected = compute_webhook_signature(secret, timestamp_header.strip(), raw_body)
    if not hmac.compare_digest(expected, signature_header.strip()):
        raise UnauthorizedError(
            "Invalid webhook signature.",
            code="invalid_webhook_signature",
        )
