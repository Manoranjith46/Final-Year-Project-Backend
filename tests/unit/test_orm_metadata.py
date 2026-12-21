"""Offline unit tests verifying ORM metadata, safety invariants, and migration DDL."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import DateTime
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from tests.fixtures.seed import build_synthetic_seed

from ev_masre_core.persistence import Base, models
from ev_masre_core.persistence.enums import (
    AgentExecutionStatus,
    ConfidenceLevel,
    InvestigationStatus,
    VerificationVerdict,
)

EXPECTED_TABLES = {
    "users",
    "roles",
    "permissions",
    "role_permissions",
    "user_sessions",
    "workspaces",
    "workspace_members",
    "password_reset_tokens",
    "projects",
    "project_members",
    "integrations",
    "integration_credentials",
    "watch_sessions",
    "watch_checkpoints",
    "watch_events",
    "incidents",
    "incident_events",
    "evidence_bundles",
    "evidence_records",
    "evidence_bundle_items",
    "investigations",
    "agent_execution_runs",
    "diagnoses",
    "evidence_citations",
    "verification_results",
    "policies",
    "policy_decisions",
    "remediation_actions",
    "approval_requests",
    "approval_decisions",
    "execution_attempts",
    "recovery_checks",
    "reports",
    "audit_events",
    "workflow_runs",
    "workflow_checkpoints",
    "outbox_events",
    "job_records",
    "idempotency_keys",
}


def test_all_expected_tables_registered_and_no_vectors() -> None:
    assert models is not None
    actual = set(Base.metadata.tables.keys())
    assert actual == EXPECTED_TABLES
    assert len(actual) == 39

    # Ensure NO vector/embedding tables or columns leaked into PostgreSQL.
    for table_name, table in Base.metadata.tables.items():
        assert "embedding" not in table_name.lower()
        assert "vector" not in table_name.lower()
        for col in table.columns:
            assert "embedding" not in col.name.lower()
            assert "vector" not in col.name.lower()


def test_no_plaintext_secret_columns_and_append_only_tables() -> None:
    forbidden_cols = {"password", "plaintext_password", "refresh_token", "api_key", "raw_secret"}
    for table_name, table in Base.metadata.tables.items():
        col_names = {c.name for c in table.columns}
        assert not (col_names & forbidden_cols), f"Forbidden column on {table_name}"
        for col in table.columns:
            if isinstance(col.type, DateTime):
                assert col.type.timezone is True, f"{table_name}.{col.name} must be tz-aware"

    # Append-only audit/event/decision tables omit updated_at.
    for append_only in (
        "audit_events",
        "incident_events",
        "approval_decisions",
        "policy_decisions",
        "recovery_checks",
        "watch_events",
    ):
        assert "updated_at" not in Base.metadata.tables[append_only].columns


def test_ai_safety_and_cross_workspace_constraints() -> None:
    inv_checks = {
        str(c.sqltext)
        for c in Base.metadata.tables["investigations"].constraints
        if c.__class__.__name__ == "CheckConstraint"
    }
    assert "approval_required = true" in inv_checks
    assert "remediation_executed = false" in inv_checks

    rem_checks = {
        str(c.sqltext)
        for c in Base.metadata.tables["remediation_actions"].constraints
        if c.__class__.__name__ == "CheckConstraint"
    }
    assert "requires_human_approval = true" in rem_checks

    # Composite workspace FKs prevent cross-workspace associations.
    for table_name, fk_name in (
        ("project_members", "fk_project_members_ws_project"),
        ("incidents", "fk_incidents_ws_project"),
        ("investigations", "fk_investigations_ws_incident"),
        ("approval_requests", "fk_approvals_ws_remediation"),
        ("recovery_checks", "fk_recovery_checks_ws_remediation"),
        ("evidence_citations", "fk_citations_ws_evidence"),
    ):
        fk_names = {fk.name for fk in Base.metadata.tables[table_name].foreign_key_constraints}
        assert fk_name in fk_names, f"Missing {fk_name} on {table_name}"

    # Verify audit_events has NO CASCADE delete from workspaces.
    for fk in Base.metadata.tables["audit_events"].foreign_key_constraints:
        assert fk.ondelete != "CASCADE"


def test_enums_reconciled_with_ai_contracts() -> None:
    assert {"completed", "partial", "inconclusive", "failed"}.issubset(
        {s.value for s in InvestigationStatus}
    )
    assert {s.value for s in AgentExecutionStatus} == {
        "success",
        "partial",
        "no_data",
        "timed_out",
        "failed",
        "skipped",
    }
    assert {v.value for v in VerificationVerdict} == {
        "verified",
        "partially_verified",
        "rejected",
        "inconclusive",
    }
    assert {c.value for c in ConfidenceLevel} == {"high", "medium", "low", "unknown"}


def test_alembic_migration_matches_orm_metadata_exactly() -> None:
    migration_path = Path("migrations/versions/0001_initial_schema.py")
    assert migration_path.is_file()
    spec = importlib.util.spec_from_file_location("m0001", migration_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.revision == "0001_initial_schema"
    assert mod.down_revision is None

    dialect = postgresql.dialect()
    expected_up: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name == "password_reset_tokens":
            continue
        expected_up.append(str(CreateTable(table).compile(dialect=dialect)).strip())
        for idx in sorted(table.indexes, key=lambda x: x.name or ""):
            expected_up.append(str(CreateIndex(idx).compile(dialect=dialect)).strip())

    assert list(mod.UPGRADE_STATEMENTS) == expected_up
    assert len(mod.DOWNGRADE_STATEMENTS) == len(expected_up)


def test_synthetic_seed_is_deterministic_and_credential_free() -> None:
    b1 = build_synthetic_seed()
    b2 = build_synthetic_seed()
    assert b1.workspace_alpha.id == b2.workspace_alpha.id
    assert b1.workspace_alpha.id != b1.workspace_beta.id
    assert b1.incident_alpha.workspace_id == b1.workspace_alpha.id
    assert b1.investigation_alpha.approval_required is True
    assert b1.investigation_alpha.remediation_executed is False
    assert b1.remediation_alpha.requires_human_approval is True
    assert len(b1.remediation_alpha.params_hash) == 64
