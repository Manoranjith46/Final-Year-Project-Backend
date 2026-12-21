"""Provider-independent normalized operational observation schemas & UTC helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from ev_masre_core.observability.logging import scrub_secrets


class DataAvailability(StrEnum):
    """Distinguishes real data availability from healthy zero-valued observations."""

    AVAILABLE = "available"
    EMPTY = "empty"
    STALE = "stale"
    PARTIAL = "partial"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PERMISSION_FAILURE = "permission_failure"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"


def ensure_utc(ts: datetime) -> datetime:
    """Validate timezone-aware timestamp and normalize to UTC."""
    if ts.tzinfo is None:
        raise ValueError("Observation timestamps must be timezone-aware.")
    return ts.astimezone(UTC)


class NormalizedObservation(BaseModel):
    """Canonical provider-independent operational observation with provenance."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(default_factory=lambda: uuid4().hex)
    schema_version: str = "1.0"
    observation_type: str
    source_provider: str
    integration_id: UUID | None = None
    workspace_id: UUID
    project_id: UUID | None = None
    service: str
    observed_at: datetime
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))
    source_ref: str
    metric_name: str | None = None
    metric_unit: str | None = None
    metric_value: float | None = None
    log_level: str | None = None
    message: str | None = None
    alert_state: str | None = None
    provider_event_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def scrubbed(self) -> NormalizedObservation:
        """Return a copy with sensitive patterns scrubbed from untrusted message text."""
        if self.message is None:
            return self
        return self.model_copy(update={"message": scrub_secrets(self.message)})
