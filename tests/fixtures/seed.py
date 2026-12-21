"""Deterministic synthetic seed builder for isolated test databases.

Contains NO real credentials, NO default admin password, and NO real telemetry.
Never invoked automatically during application startup.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from ev_masre_core.persistence.enums import (
    EvidenceSourceAgent,
    IncidentSeverity,
    IncidentStatus,
    InvestigationStatus,
    RiskLevel,
)
from ev_masre_core.persistence.models import (
    EvidenceRecord,
    Incident,
    Investigation,
    Project,
    RemediationAction,
    Role,
    User,
    Workspace,
    WorkspaceMember,
)

# Deliberately non-loginable synthetic marker (NOT a usable password hash).
SYNTHETIC_PASSWORD_HASH = "$argon2id$v=19$synthetic-non-loginable-test-fixture-only"
SYNTHETIC_BASE_TIME = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _det_uuid(label: str) -> UUID:
    digest = hashlib.sha256(f"ev-masre-seed:{label}".encode()).digest()
    return UUID(bytes=digest[:16], version=4)


def _det_sha256(label: str) -> str:
    return hashlib.sha256(f"ev-masre-params:{label}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class SyntheticSeedBundle:
    """Deterministic collection of synthetic test records across two workspaces."""

    role_operator: Role
    user_alpha: User
    user_beta: User
    workspace_alpha: Workspace
    workspace_beta: Workspace
    member_alpha: WorkspaceMember
    member_beta: WorkspaceMember
    project_alpha: Project
    project_beta: Project
    incident_alpha: Incident
    evidence_alpha: EvidenceRecord
    investigation_alpha: Investigation
    remediation_alpha: RemediationAction


def build_synthetic_seed() -> SyntheticSeedBundle:
    """Construct repeatable synthetic ORM objects without touching any database."""
    role_op = Role(
        id=_det_uuid("role-operator"),
        name="operator",
        description="Synthetic operator role",
        is_system=True,
    )
    user_a = User(
        id=_det_uuid("user-alpha"),
        email="alpha.operator@example.test",
        password_hash=SYNTHETIC_PASSWORD_HASH,
        full_name="Alpha Test Operator",
        is_active=True,
    )
    user_b = User(
        id=_det_uuid("user-beta"),
        email="beta.operator@example.test",
        password_hash=SYNTHETIC_PASSWORD_HASH,
        full_name="Beta Test Operator",
        is_active=True,
    )
    ws_a = Workspace(
        id=_det_uuid("ws-alpha"),
        slug="alpha-workspace",
        name="Alpha Test Workspace",
        created_by=user_a.id,
    )
    ws_b = Workspace(
        id=_det_uuid("ws-beta"),
        slug="beta-workspace",
        name="Beta Test Workspace",
        created_by=user_b.id,
    )
    member_a = WorkspaceMember(
        id=_det_uuid("member-alpha"),
        workspace_id=ws_a.id,
        user_id=user_a.id,
        role_id=role_op.id,
        joined_at=SYNTHETIC_BASE_TIME,
    )
    member_b = WorkspaceMember(
        id=_det_uuid("member-beta"),
        workspace_id=ws_b.id,
        user_id=user_b.id,
        role_id=role_op.id,
        joined_at=SYNTHETIC_BASE_TIME,
    )
    proj_a = Project(
        id=_det_uuid("proj-alpha"),
        workspace_id=ws_a.id,
        slug="checkout-api",
        name="Checkout API (Synthetic)",
        environment="test",
    )
    proj_b = Project(
        id=_det_uuid("proj-beta"),
        workspace_id=ws_b.id,
        slug="billing-api",
        name="Billing API (Synthetic)",
        environment="test",
    )
    inc_a = Incident(
        id=_det_uuid("inc-alpha"),
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        title="Synthetic latency spike on checkout-api",
        symptom_summary="Synthetic test incident summary.",
        severity=IncidentSeverity.HIGH.value,
        status=IncidentStatus.OPEN.value,
        service_names=["checkout-api"],
        dedup_key="checkout-api:latency-spike:test",
        source="synthetic_fixture",
        correlation_id="corr-seed-alpha-001",
        detected_at=SYNTHETIC_BASE_TIME,
    )
    ev_a = EvidenceRecord(
        id=_det_uuid("ev-alpha"),
        workspace_id=ws_a.id,
        incident_id=inc_a.id,
        external_evidence_id="tel-ev-001",
        source_agent=EvidenceSourceAgent.TELEMETRY.value,
        category="metric_anomaly",
        title="Latency threshold breach",
        summary="Synthetic telemetry anomaly above baseline.",
        facts={"metric": "latency_ms", "value": 1450.0},
        provenance={"source_system": "synthetic_prometheus", "locator": "metric:latency_ms"},
        observed_at=SYNTHETIC_BASE_TIME - timedelta(minutes=2),
        confidence_score=Decimal("0.880"),
    )
    inv_a = Investigation(
        id=_det_uuid("inv-alpha"),
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        incident_id=inc_a.id,
        trace_id="trace-seed-alpha-001",
        status=InvestigationStatus.QUEUED.value,
        approval_required=True,
        remediation_executed=False,
    )
    rem_a = RemediationAction(
        id=_det_uuid("rem-alpha"),
        workspace_id=ws_a.id,
        incident_id=inc_a.id,
        investigation_id=inv_a.id,
        action_type="rollback_config",
        target_service="checkout-api",
        description="Synthetic advisory rollback proposal.",
        parameters={"config_key": "acquire_timeout_ms", "target_value": 1500},
        params_hash=_det_sha256("rem-alpha"),
        risk_level=RiskLevel.MEDIUM.value,
        requires_human_approval=True,
        idempotency_key="idemp-seed-rem-alpha-001",
    )
    return SyntheticSeedBundle(
        role_operator=role_op,
        user_alpha=user_a,
        user_beta=user_b,
        workspace_alpha=ws_a,
        workspace_beta=ws_b,
        member_alpha=member_a,
        member_beta=member_b,
        project_alpha=proj_a,
        project_beta=proj_b,
        incident_alpha=inc_a,
        evidence_alpha=ev_a,
        investigation_alpha=inv_a,
        remediation_alpha=rem_a,
    )
