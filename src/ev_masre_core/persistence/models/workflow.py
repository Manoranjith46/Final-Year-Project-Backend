"""Reports, append-only audit events, durable workflow, outbox, and idempotency models."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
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
from ev_masre_core.persistence.enums import (
    JobStatus,
    OutboxStatus,
    ReportFormat,
    ReportStatus,
)


class Report(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Automated incident investigation report record."""

    __tablename__ = "reports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_reports_ws_incident",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "investigation_id"],
            ["investigations.workspace_id", "investigations.id"],
            ondelete="SET NULL",
            name="fk_reports_ws_investigation",
        ),
        CheckConstraint("format IN ('markdown', 'json', 'pdf')", name="report_format_valid"),
        CheckConstraint(
            "status IN ('queued', 'generating', 'ready', 'failed')",
            name="report_status_valid",
        ),
        Index("ix_reports_incident_created", "incident_id", "created_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    format: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ReportFormat.MARKDOWN.value,
        server_default=text("'markdown'"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ReportStatus.QUEUED.value,
        server_default=text("'queued'"),
    )
    content_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    storage_uri: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    generated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class AuditEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only immutable security and operational audit event.

    Uses ``ON DELETE SET NULL`` / no cascade from operational records so
    audit history survives entity archival or deletion.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("outcome IN ('success', 'denied', 'failure')", name="audit_outcome_valid"),
        Index("ix_audit_events_ws_occurred", "workspace_id", "occurred_at"),
        Index("ix_audit_events_correlation_id", "correlation_id"),
        Index("ix_audit_events_resource", "resource_type", "resource_id"),
    )

    workspace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WorkflowRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable workflow execution tracking independent of Redis state."""

    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_workflow_runs_workspace_id_id"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'retrying', 'dlq', 'cancelled')",
            name="workflow_status_valid",
        ),
        Index("ix_workflow_runs_ws_status", "workspace_id", "status"),
        Index("ix_workflow_runs_correlation", "correlation_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    workflow_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=JobStatus.QUEUED.value,
        server_default=text("'queued'"),
    )
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowCheckpoint(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable step checkpoint enabling safe worker restart recovery."""

    __tablename__ = "workflow_checkpoints"
    __table_args__ = (
        UniqueConstraint("workflow_run_id", "step_name"),
        ForeignKeyConstraint(
            ["workspace_id", "workflow_run_id"],
            ["workflow_runs.workspace_id", "workflow_runs.id"],
            ondelete="CASCADE",
            name="fk_wf_checkpoints_ws_run",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    workflow_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    step_name: Mapped[str] = mapped_column(String(100), nullable=False)
    step_state: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OutboxEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Transactional outbox row committed atomically with domain changes."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'published', 'failed')", name="outbox_status_valid"),
        CheckConstraint("attempts >= 0", name="outbox_attempts_non_negative"),
        Index(
            "ix_outbox_events_pending_available",
            "status",
            "available_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_outbox_events_correlation", "correlation_id"),
    )

    workspace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    stream_name: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=OutboxStatus.PENDING.value,
        server_default=text("'pending'"),
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class JobRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable worker job tracking, lease state, retries, and DLQ metadata."""

    __tablename__ = "job_records"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'retrying', 'dlq', 'cancelled')",
            name="job_status_valid",
        ),
        CheckConstraint("attempts >= 0", name="job_attempts_non_negative"),
        CheckConstraint("max_attempts >= 1", name="job_max_attempts_positive"),
        Index("ix_job_records_status_locked", "status", "locked_until"),
        Index("ix_job_records_type_status", "job_type", "status"),
    )

    workspace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    stream_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=JobStatus.QUEUED.value,
        server_default=text("'queued'"),
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checkpoint: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IdempotencyKey(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Stores scoped HTTP/workflow idempotency keys and cached responses."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("scope_key"),
        CheckConstraint("length(request_hash) = 64", name="idempotency_req_hash_sha256_len"),
        Index("ix_idempotency_keys_expires_at", "expires_at"),
    )

    workspace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    scope_key: Mapped[str] = mapped_column(String(256), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
