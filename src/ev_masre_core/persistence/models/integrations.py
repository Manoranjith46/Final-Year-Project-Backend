"""External integration, encrypted credential, and watch ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from ev_masre_core.persistence.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from ev_masre_core.persistence.enums import IntegrationHealthStatus, WatchStatus


class Integration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """External telemetry, VCS, webhook, or remediation connector metadata.

    Raw secrets are NEVER stored in this table.
    """

    __tablename__ = "integrations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name"),
        UniqueConstraint("workspace_id", "id", name="uq_integrations_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="SET NULL",
            name="fk_integrations_ws_project",
        ),
        CheckConstraint(
            "provider_type IN ('prometheus', 'loki', 'github', 'webhook', 'otlp', 'container_api')",
            name="integration_type_valid",
        ),
        CheckConstraint(
            "health_status IN ('unknown', 'healthy', 'degraded', 'unavailable')",
            name="integration_health_valid",
        ),
        Index("ix_integrations_workspace_type", "workspace_id", "provider_type"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    provider_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    endpoint_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    permissions_scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    scoped_resources: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    health_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=IntegrationHealthStatus.UNKNOWN.value,
        server_default=text("'unknown'"),
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IntegrationCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Encrypted credential blob (AEAD ciphertext/nonce only — never plaintext)."""

    __tablename__ = "integration_credentials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "integration_id"],
            ["integrations.workspace_id", "integrations.id"],
            ondelete="CASCADE",
            name="fk_integration_credentials_ws_integration",
        ),
        CheckConstraint("octet_length(ciphertext) > 0", name="ciphertext_non_empty"),
        CheckConstraint("octet_length(nonce) >= 12", name="nonce_min_len"),
        Index("ix_integration_credentials_int_ver", "integration_id", "key_version"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    integration_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    credential_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    key_version: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    aad_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WatchSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Monitoring/polling watch configuration scoped to a workspace & project."""

    __tablename__ = "watch_sessions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_watch_sessions_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="CASCADE",
            name="fk_watch_sessions_ws_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "integration_id"],
            ["integrations.workspace_id", "integrations.id"],
            ondelete="RESTRICT",
            name="fk_watch_sessions_ws_integration",
        ),
        CheckConstraint(
            "status IN ('active', 'paused', 'stopped', 'error')",
            name="watch_status_valid",
        ),
        CheckConstraint("poll_interval_sec >= 5", name="poll_interval_min"),
        Index("ix_watch_sessions_ws_proj_status", "workspace_id", "project_id", "status"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    integration_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    service_name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=WatchStatus.PAUSED.value,
        server_default=text("'paused'"),
    )
    query_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    poll_interval_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=60)


class WatchCheckpoint(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Latest processed cursor/timestamp for a watch session."""

    __tablename__ = "watch_checkpoints"
    __table_args__ = (
        UniqueConstraint("watch_session_id"),
        ForeignKeyConstraint(
            ["workspace_id", "watch_session_id"],
            ["watch_sessions.workspace_id", "watch_sessions.id"],
            ondelete="CASCADE",
            name="fk_watch_checkpoints_ws_watch",
        ),
        CheckConstraint("consecutive_failures >= 0", name="watch_failures_non_negative"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    watch_session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    cursor_value: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class WatchEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable signal/lifecycle event emitted by a watch session."""

    __tablename__ = "watch_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "watch_session_id"],
            ["watch_sessions.workspace_id", "watch_sessions.id"],
            ondelete="CASCADE",
            name="fk_watch_events_ws_watch",
        ),
        Index("ix_watch_events_watch_occurred", "watch_session_id", "occurred_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    watch_session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
