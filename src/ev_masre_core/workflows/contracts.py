"""Versioned job message envelopes, job types, failure taxonomy, and retry policy."""

from __future__ import annotations

import random
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

CURRENT_MESSAGE_SCHEMA_VERSION = "1.0"
SUPPORTED_MESSAGE_VERSIONS = frozenset({CURRENT_MESSAGE_SCHEMA_VERSION})


class JobType(StrEnum):
    """Approved durable background job types."""

    WATCH_ACTIVATE = "watch.activate"
    WATCH_DEACTIVATE = "watch.deactivate"
    MONITORING_ITERATION = "monitoring.iteration"
    EVENT_PROCESS = "event.process"
    EVIDENCE_COLLECT = "evidence.collect"
    # Reserved for Phase 8 — kept durably pending, NEVER invoked in Phase 7.
    AI_INVESTIGATION_PENDING = "ai.investigation"


class FailureCategory(StrEnum):
    """Normalized failure classification driving retry vs. dead-letter disposition."""

    TRANSIENT_CONNECTOR = "transient_connector"
    CONNECTION_TIMEOUT = "connection_timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    RATE_LIMITED = "rate_limited"
    TRANSIENT_REDIS = "transient_redis"
    TRANSIENT_DATABASE = "transient_database"
    INVALID_CONFIG = "invalid_config"
    UNSUPPORTED_JOB_TYPE = "unsupported_job_type"
    AUTHORIZATION_FAILURE = "authorization_failure"
    INVALID_MESSAGE_SCHEMA = "invalid_message_schema"
    PERMANENT_PROVIDER = "permanent_provider"
    EXHAUSTED_RETRIES = "exhausted_retries"


RETRYABLE_FAILURE_CATEGORIES = frozenset(
    {
        FailureCategory.TRANSIENT_CONNECTOR,
        FailureCategory.CONNECTION_TIMEOUT,
        FailureCategory.PROVIDER_UNAVAILABLE,
        FailureCategory.RATE_LIMITED,
        FailureCategory.TRANSIENT_REDIS,
        FailureCategory.TRANSIENT_DATABASE,
    }
)


class JobMessageEnvelope(BaseModel):
    """Versioned, credential-free message envelope carried over Redis Streams.

    Carries identifiers referencing authoritative PostgreSQL rows rather than
    raw secrets, JWTs, or large evidence payloads.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=CURRENT_MESSAGE_SCHEMA_VERSION)
    message_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=128)
    job_id: UUID
    workflow_id: UUID | None = None
    job_type: str = Field(..., min_length=1, max_length=64)
    workspace_id: UUID | None = None
    project_id: UUID | None = None
    aggregate_id: UUID | None = None
    correlation_id: str = Field(..., min_length=1, max_length=128)
    created_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))
    attempt: int = Field(default=0, ge=0)
    dispatch_generation: int = Field(default=1, ge=1)


def is_retryable(category: FailureCategory) -> bool:
    """Return ``True`` only for approved transient failure categories."""
    return category in RETRYABLE_FAILURE_CATEGORIES


def compute_retry_delay_seconds(
    attempt: int,
    *,
    base_seconds: float = 2.0,
    max_seconds: float = 60.0,
    retry_after_seconds: float | None = None,
    use_jitter: bool = True,
) -> float:
    """Compute bounded exponential backoff with optional jitter."""
    if retry_after_seconds is not None and retry_after_seconds > 0:
        return min(retry_after_seconds, max_seconds)
    raw = min(base_seconds * (2 ** max(attempt - 1, 0)), max_seconds)
    if not use_jitter:
        return raw
    return min(raw + random.uniform(0.0, raw * 0.25), max_seconds)  # noqa: S311
