# Safety, Policy & Approvals Guide (Phase 9)

## Architecture & Mandatory Invariants

Phase 9 establishes deterministic, deny-by-default governance over AI-generated action recommendations:

- **AI cannot authorize, approve, or execute actions.**
- **Allowlisted actions only:** `restart_service` and `rollback_deployment` (both `executor_implemented=False` in Phase 9 — reserved for Phase 10).
- **No `eval` / arbitrary scripts / shell commands:** Policy rules use strictly typed `PolicyRules` (`extra="forbid"`), and parameter validation rejects forbidden command strings.
- **Explicit deny overrides permissive policies.**
- **Cryptographic proposal binding:** `compute_canonical_params_hash()` binds `catalog_version`, `action_type`, `target_service`, and validated `parameters` into a SHA-256 hex digest stored on `remediation_actions.params_hash`, `approval_requests.action_params_hash`, and `approval_decisions.action_params_hash`.
- **Server-derived approver identity & human-only check:** Non-human actor types (`ai_agent`, `worker`) are rejected with `403`.
- **Fail-closed expiry & invalidation:** Expired approvals transition to `expired`, modified proposals invalidate approvals (`cancelled`), and `validate_execution_eligibility()` re-checks every condition before Phase 10 execution.

## API Surface

### Policy APIs (`/api/v1/policies`)
- `POST /api/v1/policies` (`policy:manage`) — create version 1
- `GET /api/v1/policies` (`policy:read`) — list workspace policies
- `POST /api/v1/policies/evaluate` (`policy:read`) — deterministic evaluation (static route before `/{policy_id}`)
- `GET /api/v1/policies/{policy_id}` (`policy:read`) — retrieve policy
- `PATCH /api/v1/policies/{policy_id}` (`policy:manage`) — archive prior row, insert immutable bumped version
- `DELETE /api/v1/policies/{policy_id}` (`policy:manage`) — soft archive (preserves audit history)

### Approval APIs (`/api/v1/approvals`)
- `GET /api/v1/approvals` (`approval:read`) — list requests with optional `status` filter
- `GET /api/v1/approvals/{approval_id}` (`approval:read`) — retrieve request
- `GET /api/v1/approvals/{approval_id}/status` (`approval:read`) — concise status (`remediation_executed: false`)
- `POST /api/v1/approvals/{approval_id}/approve` (`approval:decide`) — record human approval
- `POST /api/v1/approvals/{approval_id}/reject` (`approval:decide`) — record human rejection

## Phase 10 Handoff Contract

`ExecutionAuthorizationHandoff` carries `proposal_id`, `approval_request_id`, `approver_id`, `params_hash`, `policy_id`, `policy_version`, `expires_at`, `idempotency_key`, `correlation_id`, and `execution_status="pending_phase_10"`. Phase 10 MUST re-run `validate_execution_eligibility()` immediately prior to any external operation and consume authorization atomically.

