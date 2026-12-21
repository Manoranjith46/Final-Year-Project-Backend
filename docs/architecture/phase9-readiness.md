# Phase 9 Readiness — Safety, Policy & Approvals

## Available Handoff Baseline

- **AI-Recommended Actions:** Persisted in `remediation_actions` with `status="proposed"`, `origin="ai_advisory"`, `requires_human_approval=True`, canonical SHA-256 `params_hash`, and `risk_level`.
- **Database Safety Enforcement:** PostgreSQL `CHECK` constraints enforce `investigations.approval_required = true`, `investigations.remediation_executed = false`, and `remediation_actions.requires_human_approval = true`.
- **Evidence & Verification:** `diagnoses`, `verification_results`, `evidence_records`, and `agent_execution_runs` are persisted and exposed via workspace-scoped `/api/v1/investigations/*` and `/api/v1/agents/*` APIs.
- **Policy & Approval Tables Ready:** `policies`, `policy_decisions`, `approval_requests`, `approval_decisions`, `remediation_attempts`, and `recovery_checks` already exist in the Phase 3 schema.

## Proposed Phase 9 Task List (Do Not Implement Yet)

1. Review Phase 8 completion report and live verification status.
2. Implement deterministic policy evaluation engine (explicit allowlist, risk tiers, workspace overrides).
3. Implement policy management APIs (`/api/v1/policies`).
4. Implement human approval request lifecycle, expiry, and approver separation-of-duties checks.
5. Implement approval APIs (`/api/v1/approvals`).
6. Implement pre-execution re-evaluation gate verifying unchanged `params_hash`, policy version, and valid approval.
7. Integrate immutable audit events and incident state transitions (`awaiting_approval` / `rejected`).
8. Add comprehensive security, bypass-attempt, concurrency, and expiry tests.

