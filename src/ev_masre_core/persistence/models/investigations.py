"""AI investigation, agent run, diagnosis, verification, and citation models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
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
from ev_masre_core.persistence.enums import InvestigationStatus


class Investigation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable investigation run aligned with AI ``CoreInvestigationResponse``.

    Enforces structural AI safety invariants directly at the database level:
    ``approval_required = TRUE`` and ``remediation_executed = FALSE``.
    """

    __tablename__ = "investigations"
    __table_args__ = (
        UniqueConstraint("trace_id"),
        UniqueConstraint("workspace_id", "id", name="uq_investigations_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_investigations_ws_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_investigations_ws_incident",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'partial', "
            "'inconclusive', 'failed', 'cancelled')",
            name="investigation_status_valid",
        ),
        CheckConstraint(
            "verification_verdict IS NULL OR verification_verdict IN "
            "('verified', 'partially_verified', 'rejected', 'inconclusive')",
            name="investigation_verdict_valid",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
            name="investigation_confidence_range",
        ),
        CheckConstraint("approval_required = true", name="ai_approval_required_true"),
        CheckConstraint("remediation_executed = false", name="ai_remediation_executed_false"),
        CheckConstraint("refinement_attempts >= 0 AND refinement_attempts <= 1", name="ref_0_1"),
        Index("ix_investigations_incident_created", "incident_id", "created_at"),
        Index("ix_investigations_workspace_status", "workspace_id", "status"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    contract_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=InvestigationStatus.QUEUED.value,
        server_default=text("'queued'"),
    )
    ai_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verification_verdict: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confidence_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    confidence_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    refinement_attempts: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )
    approval_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    remediation_executed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    total_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Note: Mirrors AI CoreInvestigationResponse.total_usage without fabricating split values.
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    failure_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    warnings: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    errors: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentExecutionRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Per-agent execution metadata from AI ``stage_statuses`` / ``trace_summary``."""

    __tablename__ = "agent_execution_runs"
    __table_args__ = (
        UniqueConstraint("investigation_id", "agent_name"),
        ForeignKeyConstraint(
            ["workspace_id", "investigation_id"],
            ["investigations.workspace_id", "investigations.id"],
            ondelete="CASCADE",
            name="fk_agent_runs_ws_investigation",
        ),
        CheckConstraint(
            "status IN ('success', 'partial', 'no_data', 'timed_out', 'failed', 'skipped')",
            name="agent_exec_status_valid",
        ),
        Index("ix_agent_execution_runs_investigation", "investigation_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    model_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    warnings: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Diagnosis(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Ranked root-cause hypothesis produced by the Diagnosis Agent."""

    __tablename__ = "diagnoses"
    __table_args__ = (
        UniqueConstraint("investigation_id", "rank"),
        UniqueConstraint("workspace_id", "id", name="uq_diagnoses_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "investigation_id"],
            ["investigations.workspace_id", "investigations.id"],
            ondelete="CASCADE",
            name="fk_diagnoses_ws_investigation",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_diagnoses_ws_incident",
        ),
        CheckConstraint("rank >= 1", name="diagnosis_rank_positive"),
        CheckConstraint(
            "confidence_score >= 0.0 AND confidence_score <= 1.0",
            name="diagnosis_confidence_range",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    root_cause_summary: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    confidence_level: Mapped[str] = mapped_column(String(16), nullable=False)
    distinction_notes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )


class EvidenceCitation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Links a diagnosis hypothesis to a persisted evidence record."""

    __tablename__ = "evidence_citations"
    __table_args__ = (
        UniqueConstraint(
            "diagnosis_id", "evidence_record_id", "stance", name="uq_citation_diag_ev_stance"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "diagnosis_id"],
            ["diagnoses.workspace_id", "diagnoses.id"],
            ondelete="CASCADE",
            name="fk_citations_ws_diagnosis",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "evidence_record_id"],
            ["evidence_records.workspace_id", "evidence_records.id"],
            ondelete="RESTRICT",
            name="fk_citations_ws_evidence",
        ),
        CheckConstraint(
            "stance IN ('supporting', 'contradicting')",
            name="citation_stance_valid",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    diagnosis_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    evidence_record_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    stance: Mapped[str] = mapped_column(String(20), nullable=False)


class VerificationResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Independent verification verdict and findings for an investigation."""

    __tablename__ = "verification_results"
    __table_args__ = (
        UniqueConstraint("investigation_id"),
        ForeignKeyConstraint(
            ["workspace_id", "investigation_id"],
            ["investigations.workspace_id", "investigations.id"],
            ondelete="CASCADE",
            name="fk_verification_ws_investigation",
        ),
        CheckConstraint(
            "verdict IN ('verified', 'partially_verified', 'rejected', 'inconclusive')",
            name="verification_verdict_valid",
        ),
        CheckConstraint(
            "calibrated_confidence >= 0.0 AND calibrated_confidence <= 1.0",
            name="verification_confidence_range",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    investigation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    safety_compliant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    calibrated_confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    checks_passed: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    issues_found: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    critique_for_retry: Mapped[str | None] = mapped_column(Text, nullable=True)
