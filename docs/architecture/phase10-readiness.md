# Phase 10 Readiness — Remediation & Recovery

## Available Safety & Authorization Baseline

- **Allowlisted Action Catalog:** `restart_service` and `rollback_deployment` (`ACTION_CATALOG_VERSION="1.0"`, both `executor_implemented=False`).
- **Deterministic Policy Engine:** Deny-by-default evaluation with explicit-deny precedence and persisted `policy_decisions`.
- **Bound Human Approvals:** `approval_requests` and append-only `approval_decisions` bound via SHA-256 `action_params_hash`.
- **Phase 10 Handoff Validator:** `ExecutionAuthorizationHandoff` and `validate_execution_eligibility()` ready for immediate pre-execution re-validation.
- **Database Tables Ready:** `execution_attempts` and `recovery_checks` already exist in the Phase 3 schema.

## Proposed Phase 10 Task List (Do Not Implement Yet)

1. Review Phase 9 completion report and live verification status.
2. Implement restricted, allowlisted remediation executor handlers (`restart_service`, `rollback_deployment`).
3. Enforce immediate pre-execution re-validation via `validate_execution_eligibility()` and atomic single-use claim.
4. Persist bounded `execution_attempts` with operation idempotency and timeout handling.
5. Implement post-remediation `recovery_checks` evaluating service health & telemetry criteria.
6. Transition incidents to `resolved` **only after** verified recovery passes; escalate to `needs_attention` on failure.
7. Add dry-run/sandboxed executor tests, failure-injection tests, and duplicate-execution prevention tests.

