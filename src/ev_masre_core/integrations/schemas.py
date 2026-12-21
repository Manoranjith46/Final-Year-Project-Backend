"""Pydantic request and response schemas for integration APIs (write-only secrets)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class IntegrationCreateRequest(BaseModel):
    """Registers an external integration (credentials are strictly write-only)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workspace_id: UUID
    project_id: UUID | None = None
    provider_type: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    endpoint_url: str = Field(..., min_length=1, max_length=1024)
    config: dict[str, Any] = Field(default_factory=dict)
    permissions_scope: dict[str, Any] = Field(default_factory=dict)
    scoped_resources: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any] | None = None


class IntegrationUpdateRequest(BaseModel):
    """Updates integration config (cannot spoof health_status or last_checked_at)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=160)
    endpoint_url: str | None = Field(default=None, min_length=1, max_length=1024)
    is_enabled: bool | None = None
    config: dict[str, Any] | None = None
    permissions_scope: dict[str, Any] | None = None
    scoped_resources: dict[str, Any] | None = None


class CredentialRotateRequest(BaseModel):
    """Replaces stored encrypted provider credentials (does not revoke upstream)."""

    model_config = ConfigDict(extra="forbid")

    credentials: dict[str, Any] = Field(..., min_length=1)


class IntegrationResponse(BaseModel):
    """Safe integration metadata response (never contains credentials or ciphertext)."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    workspace_id: UUID
    project_id: UUID | None
    provider_type: str
    name: str
    endpoint_url: str | None
    is_enabled: bool
    permissions_scope: dict[str, Any]
    config: dict[str, Any]
    scoped_resources: dict[str, Any]
    health_status: str
    last_checked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class IntegrationStatusEntry(BaseModel):
    """Stored historical status entry (not a live provider probe)."""

    model_config = ConfigDict(extra="forbid")

    integration_id: UUID
    workspace_id: UUID
    provider_type: str
    name: str
    is_enabled: bool
    health_status: str
    last_checked_at: datetime | None
    status_source: str = "stored_last_probe"


class IntegrationStatusListResponse(BaseModel):
    """Response schema for ``GET /api/v1/system/integrations/status``."""

    model_config = ConfigDict(extra="forbid")

    items: list[IntegrationStatusEntry]
