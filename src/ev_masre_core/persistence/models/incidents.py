"""Incident, timeline event, evidence record, and bundle ORM models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from ev_masre_core.persistence.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from ev_masre_core.persistence.enums import IncidentSeverity, IncidentStatus


class Incident(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authoritative incident record scoped to a workspace and project."""

    __tablename__ = "incidents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_incidents_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_incidents_ws_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_integration_id"],
            ["integrations.workspace_id", "integrations.id"],
            ondelete="SET NULL",
            name="fk_incidents_ws_integration",
        ),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high', 'critical')",
            name="incident_severity_valid",
        ),
        CheckConstraint(
            "status IN ('open', 'investigating', 'awaiting_approval', 'remediating', "
            "'verifying_recovery', 'monitoring', 'needs_attention', 'resolved')",
            name="incident_status_valid",
        ),
        Index(
            "uq_incidents_active_dedup",
            "workspace_id",
            "project_id",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL AND status <> 'resolved'"),
        ),
        Index(
            "ix_incidents_ws_proj_status_created",
            "workspace_id",
            "project_id",
            "status",
            "created_at",
        ),
        Index("ix_incidents_correlation_id", "correlation_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    assignee_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_integration_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    symptom_summary: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=IncidentSeverity.MEDIUM.value,
        server_default=text("'medium'"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=IncidentStatus.OPEN.value,
        server_default=text("'open'"),
    )
    service_names: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        default=list,
        server_default=text("'{}'::text[]"),
    )
    dedup_key: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="manual")
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only chronological timeline event for an incident."""

    __tablename__ = "incident_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_incident_events_ws_incident",
        ),
        Index("ix_incident_events_incident_occurred", "incident_id", "occurred_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EvidenceBundle(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Logical collection of evidence records for an incident window."""

    __tablename__ = "evidence_bundles"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_evidence_bundles_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_evidence_bundles_ws_incident",
        ),
        Index("ix_evidence_bundles_incident_created", "incident_id", "created_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    bundle_type: Mapped[str] = mapped_column(String(32), nullable=False, default="stage1")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvidenceRecord(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Provenance-backed evidence unit (no vector embeddings stored here)."""

    __tablename__ = "evidence_records"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_evidence_records_workspace_id_id"),
        UniqueConstraint(
            "incident_id", "external_evidence_id", name="uq_evidence_records_inc_ext_id"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_evidence_records_ws_incident",
        ),
        CheckConstraint(
            "source_agent IN ('telemetry', 'code_change', 'knowledge', 'manual')",
            name="evidence_source_agent_valid",
        ),
        CheckConstraint(
            "confidence_score >= 0.0 AND confidence_score <= 1.0",
            name="evidence_confidence_range",
        ),
        Index("ix_evidence_records_inc_agent", "incident_id", "source_agent"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    external_evidence_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_agent: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    facts: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    content_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confidence_score: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, default=Decimal("0.000")
    )


class EvidenceBundleItem(CreatedAtMixin, Base):
    """Many-to-many membership linking evidence records to evidence bundles."""

    __tablename__ = "evidence_bundle_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "bundle_id"],
            ["evidence_bundles.workspace_id", "evidence_bundles.id"],
            ondelete="CASCADE",
            name="fk_bundle_items_ws_bundle",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "evidence_record_id"],
            ["evidence_records.workspace_id", "evidence_records.id"],
            ondelete="RESTRICT",
            name="fk_bundle_items_ws_evidence",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    bundle_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    evidence_record_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
