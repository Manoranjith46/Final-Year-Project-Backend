"""Policy, approval, remediation, execution attempt, and recovery models."""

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
    SmallInteger,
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
from ev_masre_core.persistence.enums import (
    ApprovalStatus,
    RecoveryCheckStatus,
    RemediationStatus,
)


class Policy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Versioned deterministic remediation and approval policy."""

    __tablename__ = "policies"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name", "version"),
        UniqueConstraint("workspace_id", "id", name="uq_policies_workspace_id_id"),
        CheckConstraint("version >= 1", name="policy_version_positive"),
        CheckConstraint("required_approvals >= 1", name="policy_min_approvals"),
        CheckConstraint("approval_ttl_sec >= 60", name="policy_min_ttl"),
        Index("ix_policies_workspace_active", "workspace_id", "is_active"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    allowed_action_types: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        default=list,
        server_default=text("'{}'::text[]"),
    )
    rules: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    required_approvals: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default=text("1")
    )
    approval_ttl_sec: Mapped[int] = mapped_column(
        Integer, nullable=False, default=900, server_default=text("900")
    )


class RemediationAction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Proposed or approved allowlisted remediation action (never auto-approved)."""

    __tablename__ = "remediation_actions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key"),
        UniqueConstraint("workspace_id", "id", name="uq_remediation_actions_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_remediations_ws_incident",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "investigation_id"],
            ["investigations.workspace_id", "investigations.id"],
            ondelete="SET NULL",
            name="fk_remediations_ws_investigation",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "integration_id"],
            ["integrations.workspace_id", "integrations.id"],
            ondelete="SET NULL",
            name="fk_remediations_ws_integration",
        ),
        CheckConstraint("requires_human_approval = true", name="rem_requires_approval_true"),
        CheckConstraint("length(params_hash) = 64", name="rem_params_hash_sha256_len"),
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="rem_risk_level_valid",
        ),
        CheckConstraint(
            "status IN ('proposed', 'awaiting_approval', 'approved', 'executing', "
            "'verifying_recovery', 'succeeded', 'blocked_by_policy', 'rejected', "
            "'expired', 'execution_failed', 'recovery_failed', 'cancelled')",
            name="rem_status_valid",
        ),
        Index("ix_remediation_actions_incident_status", "incident_id", "status"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    investigation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    integration_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    action_type: Mapped[str] = mapped_column(String(128), nullable=False)
    target_service: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=RemediationStatus.PROPOSED.value,
        server_default=text("'proposed'"),
    )
    origin: Mapped[str] = mapped_column(String(32), nullable=False, default="ai_advisory")
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class PolicyDecision(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only deterministic policy evaluation record."""

    __tablename__ = "policy_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "policy_id"],
            ["policies.workspace_id", "policies.id"],
            ondelete="RESTRICT",
            name="fk_policy_decisions_ws_policy",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "remediation_action_id"],
            ["remediation_actions.workspace_id", "remediation_actions.id"],
            ondelete="RESTRICT",
            name="fk_policy_decisions_ws_remediation",
        ),
        CheckConstraint(
            "decision IN ('allow', 'deny', 'require_approval')",
            name="policy_decision_valid",
        ),
        CheckConstraint(
            "phase IN ('proposal', 'pre_execution')",
            name="policy_phase_valid",
        ),
        Index("ix_policy_decisions_action_eval", "remediation_action_id", "evaluated_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    policy_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    remediation_action_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    phase: Mapped[str] = mapped_column(String(32), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ApprovalRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Human approval request cryptographically bound to exact action parameters."""

    __tablename__ = "approval_requests"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_approval_requests_workspace_id_id"),
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_approvals_ws_incident",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "remediation_action_id"],
            ["remediation_actions.workspace_id", "remediation_actions.id"],
            ondelete="RESTRICT",
            name="fk_approvals_ws_remediation",
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')",
            name="approval_status_valid",
        ),
        CheckConstraint("length(action_params_hash) = 64", name="approval_hash_sha256_len"),
        CheckConstraint("required_approvals >= 1", name="approval_min_quorum"),
        Index("ix_approval_requests_ws_status_exp", "workspace_id", "status", "expires_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    remediation_action_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ApprovalStatus.PENDING.value,
        server_default=text("'pending'"),
    )
    action_params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    required_approvals: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default=text("1")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApprovalDecision(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only individual human approval or rejection decision."""

    __tablename__ = "approval_decisions"
    __table_args__ = (
        UniqueConstraint("approval_request_id", "approver_id"),
        ForeignKeyConstraint(
            ["workspace_id", "approval_request_id"],
            ["approval_requests.workspace_id", "approval_requests.id"],
            ondelete="RESTRICT",
            name="fk_approval_decisions_ws_request",
        ),
        CheckConstraint("decision IN ('approve', 'reject')", name="approval_decision_valid"),
        CheckConstraint("length(action_params_hash) = 64", name="decision_hash_sha256_len"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approval_request_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    approver_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExecutionAttempt(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Records each bounded attempt to invoke an allowlisted connector."""

    __tablename__ = "execution_attempts"
    __table_args__ = (
        UniqueConstraint("remediation_action_id", "attempt_number"),
        ForeignKeyConstraint(
            ["workspace_id", "remediation_action_id"],
            ["remediation_actions.workspace_id", "remediation_actions.id"],
            ondelete="RESTRICT",
            name="fk_exec_attempts_ws_remediation",
        ),
        CheckConstraint("attempt_number >= 1", name="attempt_number_positive"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    remediation_action_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    outcome: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RecoveryCheck(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only post-remediation health verification check."""

    __tablename__ = "recovery_checks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "incident_id"],
            ["incidents.workspace_id", "incidents.id"],
            ondelete="RESTRICT",
            name="fk_recovery_checks_ws_incident",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "remediation_action_id"],
            ["remediation_actions.workspace_id", "remediation_actions.id"],
            ondelete="RESTRICT",
            name="fk_recovery_checks_ws_remediation",
        ),
        CheckConstraint(
            "status IN ('pending', 'checking', 'passed', 'failed', 'inconclusive')",
            name="recovery_status_valid",
        ),
        Index("ix_recovery_checks_action_checked", "remediation_action_id", "checked_at"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    incident_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    remediation_action_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    check_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=RecoveryCheckStatus.PENDING.value,
        server_default=text("'pending'"),
    )
    criteria: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    observed_metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
