"""Pydantic schemas for Watch Manager REST APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class WatchCreateRequest(BaseModel):
    """Create a watch session scoped to a workspace, project, and integration."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workspace_id: UUID
    project_id: UUID
    integration_id: UUID
    service_name: str = Field(..., min_length=1, max_length=200)
    poll_interval_sec: int = Field(default=60, ge=5, le=86400)
    query_config: dict[str, Any] = Field(default_factory=dict)


class WatchUpdateRequest(BaseModel):
    """Update mutable watch settings."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    poll_interval_sec: int | None = Field(default=None, ge=5, le=86400)
    query_config: dict[str, Any] | None = None


class WatchResponse(BaseModel):
    """Watch session representation."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    workspace_id: UUID
    project_id: UUID
    integration_id: UUID
    service_name: str
    status: str
    poll_interval_sec: int
    query_config: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class WatchStatusResponse(BaseModel):
    """Distinguishes requested watch status from actual worker execution state."""

    model_config = ConfigDict(extra="forbid")

    watch_id: UUID
    status: str
    requested_state: str
    worker_execution_state: str = "not_started_phase6"
    last_seen_at: datetime | None = None
    last_success_at: datetime | None = None
    cursor_value: str | None = None
    consecutive_failures: int = 0


class WatchEventResponse(BaseModel):
    """Immutable watch event entry."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    watch_session_id: UUID
    event_type: str
    payload: dict[str, Any]
    occurred_at: datetime
