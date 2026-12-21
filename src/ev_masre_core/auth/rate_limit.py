"""Redis-backed atomic authentication rate limiter with fail-closed behavior."""

from __future__ import annotations

import hashlib
from typing import Any, Protocol, runtime_checkable

from ev_masre_core.config.settings import Settings
from ev_masre_core.observability.logging import get_logger
from ev_masre_core.shared.errors import DependencyUnavailableError, TooManyRequestsError

_logger = get_logger("auth.rate_limit")

_ATOMIC_INCR_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


@runtime_checkable
class RateLimitRedisProtocol(Protocol):
    """Subset of async Redis methods needed for atomic rate limiting."""

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        """Execute an atomic Lua script."""


def _safe_key_hash(raw: str) -> str:
    return hashlib.sha256(raw.strip().lower().encode("utf-8")).hexdigest()[:24]


async def enforce_rate_limit(
    redis_client: Any,
    settings: Settings,
    *,
    action: str,
    identifier: str,
    limit: int,
    window_seconds: int | None = None,
) -> None:
    """Enforce an atomic Redis-backed rate limit without storing raw secrets/emails.

    Raises:
        TooManyRequestsError: When the request count exceeds ``limit``.
        DependencyUnavailableError: When Redis fails and fail-closed is enabled.
    """
    if not settings.auth_rate_limit_enabled:
        return

    window = window_seconds or settings.auth_rate_limit_window_seconds
    key = f"ev:rl:auth:{action}:{_safe_key_hash(identifier)}"

    try:
        raw_result = await redis_client.eval(_ATOMIC_INCR_SCRIPT, 1, key, window)
        count = int(raw_result[0])
        ttl = max(1, int(raw_result[1]))
    except Exception as exc:
        _logger.warning(
            "Authentication rate-limit Redis failure.",
            extra={"event": "rate_limit_error", "error_code": type(exc).__name__},
        )
        if settings.auth_rate_limit_fail_closed:
            raise DependencyUnavailableError(
                "Authentication service temporarily unavailable.",
                code="rate_limit_unavailable",
            ) from exc
        return

    if count > limit:
        raise TooManyRequestsError(
            "Too many authentication requests. Please retry later.",
            code="rate_limit_exceeded",
            headers={"Retry-After": str(ttl)},
        )
