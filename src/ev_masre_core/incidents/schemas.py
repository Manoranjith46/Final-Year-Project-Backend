"""Pydantic schemas for Incident Manager, timeline, and evidence endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class IncidentCreateRequest(BaseModel):
    """Manual incident creation request."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workspace_id: UUID
    project_id: UUID
    title: str = Field(..., min_length=1, max_length=300)
    symptom_summary: str = Field(..., min_length=1, max_length=4000)
    severity: str = Field(default="medium", pattern=r"^(low|medium|high|critical)$")
    service_names: list[str] = Field(..., min_length=1)
    source_integration_id: UUID | None = None
    fingerprint: str | None = Field(default=None, max_length=256)
    detected_at: datetime | None = None


class IncidentUpdateRequest(BaseModel):
    """Update non-lifecycle metadata only (cannot bypass state transitions)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=300)
    symptom_summary: str | None = Field(default=None, min_length=1, max_length=4000)
    severity: str | None = Field(default=None, pattern=r"^(low|medium|high|critical)$")


class IncidentActionReasonRequest(BaseModel):
    """Optional audit reason for acknowledge/close/reopen operations."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(default="", max_length=1000)


class IncidentResponse(BaseModel):
    """Safe incident representation."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    workspace_id: UUID
    project_id: UUID
    title: str
    symptom_summary: str
    severity: str
    status: str
    service_names: list[str]
    source: str
    correlation_id: str
    detected_at: datetime
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class IncidentEventResponse(BaseModel):
    """Immutable incident timeline entry."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    incident_id: UUID
    event_type: str
    actor_type: str
    actor_id: UUID | None
    payload: dict[str, Any]
    occurred_at: datetime


class EvidenceRecordResponse(BaseModel):
    """Provenance-backed evidence entry."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    incident_id: UUID
    external_evidence_id: str
    source_agent: str
    category: str
    title: str
    summary: str
    facts: dict[str, Any]
    provenance: dict[str, Any]
    observed_at: datetime | None
    confidence_score: Decimal
    created_at: datetime
