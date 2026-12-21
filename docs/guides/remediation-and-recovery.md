# Remediation & Recovery Guide (Phase 10)

## Execution Architecture

Phase 10 enforces strict separation between authorization, execution, and recovery verification:

1. **Public API (`POST /api/v1/remediations/{id}/execute` → `202 Accepted`):** Enqueues a durable `remediation.execute` job (`max_attempts=1`) and pending `outbox_events` row — **never executes inline**.
2. **Final Pre-Execution Safety Gate (`validate_execution_eligibility()`):** Re-verifies approval status, UTC expiry, SHA-256 `params_hash` binding, active policy version, integration status, `ACTION` permission, incident state, and unconsumed status immediately before dispatch.
3. **Restricted Executor Registry (`ExecutorRegistry`):** Accepts only allowlisted action types (`restart_service`, `rollback_deployment`). Contains **no default fake-success executors** and rejects arbitrary commands or unregistered providers.
4. **Uncertain Outcome Protection:** Timeouts after dispatch produce `ExecutionStatus.UNCERTAIN` and are **never blindly retried**.
5. **Independent Recovery Verification (`evaluate_recovery_criteria()`):** Evaluates fresh post-action telemetry against service-specific thresholds (`max_error_rate`, `max_latency_ms`, `min_samples`, `required_healthy_ratio`). Missing/stale samples produce `inconclusive` — never healthy zero.
6. **Incident Resolution Gate:** Incidents transition to `resolved` **only** when recovery verification passes; failures escalate to `needs_attention`.

## Isolated Sandbox Boundary

No live sandbox restart or rollback was executed during Phase 10 because Docker Desktop is stopped and no real infrastructure execution was approved. Live provider adapters remain unimplemented/blocked pending explicit sandbox authorization.

