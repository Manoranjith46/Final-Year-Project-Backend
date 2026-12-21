"""Provider-independent connector capabilities, contexts, and normalized data models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ProviderCapability(StrEnum):
    """Read-only capabilities declared by an implemented connector."""

    CONNECTION_TEST = "connection_test"
    METRICS_QUERY = "metrics_query"
    LOGS_QUERY = "logs_query"
    GIT_COMMITS = "git_commits"
    DEPLOYMENTS_READ = "deployments_read"
    RESOURCE_METADATA = "resource_metadata"


class ConnectionTestStatus(StrEnum):
    """Normalized connection verification outcome states."""

    NOT_TESTED = "not_tested"
    VERIFIED = "verified"
    AUTH_FAILURE = "auth_failure"
    PERMISSION_FAILURE = "permission_failure"
    INVALID_CONFIG = "invalid_config"
    UNREACHABLE = "unreachable"
    TIMEOUT = "timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"


class ProviderDescriptor(BaseModel):
    """Metadata advertising an implemented (non-deferred) provider."""

    model_config = ConfigDict(extra="forbid")

    provider_type: str
    display_name: str
    description: str
    capabilities: list[ProviderCapability]
    supported_auth_types: list[str]
    required_read_permissions: list[str]


class IntegrationContext(BaseModel):
    """Validated integration context supplied to connector factories."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: UUID
    integration_id: UUID
    project_id: UUID | None = None
    provider_type: str
    endpoint_url: str
    config: dict[str, Any] = Field(default_factory=dict)
    permissions_scope: dict[str, Any] = Field(default_factory=dict)
    scoped_resources: dict[str, Any] = Field(default_factory=dict)


class ConnectionTestResult(BaseModel):
    """Result returned by a bounded read-only connection probe."""

    model_config = ConfigDict(extra="forbid")

    status: ConnectionTestStatus
    message: str
    checked_at: datetime
    latency_ms: float | None = None
    verified_capabilities: list[ProviderCapability] = Field(default_factory=list)


class NormalizedMetricSample(BaseModel):
    """Normalized metric observation with provenance."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    metric_name: str
    service: str
    timestamp: datetime
    value: float
    labels: dict[str, str] = Field(default_factory=dict)
    provenance_ref: str


class NormalizedLogEntry(BaseModel):
    """Normalized, secret-scrubbed log entry (untrusted operational data)."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    service: str
    timestamp: datetime
    level: str | None = None
    message: str
    labels: dict[str, str] = Field(default_factory=dict)
    provenance_ref: str


class NormalizedCommitRecord(BaseModel):
    """Normalized GitHub commit metadata without full source dumps."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    repository: str
    sha: str
    timestamp: datetime
    message: str
    author: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    provenance_ref: str


class NormalizedDeploymentRecord(BaseModel):
    """Normalized read-only deployment metadata."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    repository: str
    deployment_id: str
    environment: str | None = None
    ref: str | None = None
    timestamp: datetime
    provenance_ref: str
