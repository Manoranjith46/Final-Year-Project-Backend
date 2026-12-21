"""Pydantic schemas for telemetry read APIs and operational event ingestion."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ev_masre_core.observability.normalization import DataAvailability, NormalizedObservation


class TelemetryQueryResponse(BaseModel):
    """Normalized telemetry response distinguishing availability from healthy zeros."""

    model_config = ConfigDict(extra="forbid")

    availability: DataAvailability
    provider: str
    service: str
    window_start: datetime
    window_end: datetime
    items: list[NormalizedObservation] = Field(default_factory=list)
    message: str | None = None


class ServiceHealthResponse(BaseModel):
    """Service health summary derived without fabricating unavailable data."""

    model_config = ConfigDict(extra="forbid")

    service_id: str
    availability: DataAvailability
    status: str
    checked_at: datetime
    message: str | None = None


class OperationalEventRequest(BaseModel):
    """Signed external or internal operational event intake payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    integration_id: UUID
    delivery_id: str = Field(..., min_length=1, max_length=256)
    event_type: str = Field(..., min_length=1, max_length=128)
    service_name: str = Field(..., min_length=1, max_length=200)
    severity: str = Field(default="medium", pattern=r"^(low|medium|high|critical)$")
    fingerprint: str = Field(..., min_length=1, max_length=256)
    summary: str = Field(..., min_length=1, max_length=2000)
    observed_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class EventAcceptedResponse(BaseModel):
    """Async ``202 Accepted`` response for durable operational event ingestion."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool = True
    duplicate: bool = False
    delivery_id: str
    incident_id: UUID | None = None
    correlation_id: str
