"""Shared Pydantic schemas for error envelopes and system endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ErrorDetail(BaseModel):
    """Normalized error payload nested under the API error envelope."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None
    correlation_id: str | None = None
    timestamp: datetime


class ErrorEnvelope(BaseModel):
    """Standardized error response envelope matching Phase 1 API conventions."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorDetail


class SystemHealthResponse(BaseModel):
    """Response schema for ``GET /api/v1/system/health`` (liveness)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str
    timestamp: datetime


class DependencyStatus(BaseModel):
    """Non-sensitive status entry for a backing infrastructure dependency."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "unavailable"]
    latency_ms: float | None = Field(default=None, ge=0.0)


class ReadinessResponse(BaseModel):
    """Response schema for ``GET /api/v1/system/readiness``."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "not_ready"]
    service: str
    version: str
    environment: str
    dependencies: dict[str, DependencyStatus]
    timestamp: datetime
