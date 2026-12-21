# Phase 8 Readiness — AI–Core Private Integration

## Ready Baseline

- Phase 7 establishes PostgreSQL-authoritative job durability (`job_records`, `outbox_events`, `workflow_runs`, `workflow_checkpoints`), Redis 7 Streams transport (`RedisStreamsTransport`), `OutboxDispatcher`, `WatchScheduler`, `RecoveryCoordinator`, `AsyncWorker`, standalone `worker_main`, and authenticated workspace-scoped WebSocket `/api/v1/ws`.
- `JobType.AI_INVESTIGATION_PENDING` (`ai.investigation`) is already registered in `build_default_registry()` as a deferred handler that keeps jobs durably `queued` (`ai_investigation_deferred_to_phase_8`).
- Phase 3 persistence tables already include `investigations`, `agent_executions`, `diagnoses`, `verifications`, `evidence_citations`, and `recommended_actions`.
- Core Backend `Settings.ai_service_url` and `Settings.ai_service_timeout_seconds` are already configured with URL validation and no embedded credentials.

## Open Prerequisites Before Phase 8 Execution

1. **Docker Desktop & Live Verification:** Start Docker Desktop and run `alembic check`, PostgreSQL integration tests (`-m pg_integration`), and Redis Streams integration tests (`-m redis_integration`) against isolated test databases/prefixes.
2. **Private `/internal/v1` AI Service Contract Confirmation:** Verify exact HTTP transport, authentication token/mTLS scheme, and timeout semantics against the read-only AI repository before implementing the Phase 8 HTTP adapter.
3. **Preserve AI Safety Invariants:** Maintain `approval_required: Literal[True]`, `remediation_executed: Literal[False]`, and `RecommendedAction.requires_human_approval: Literal[True]` at the AI–Core boundary.
4. **No Direct AI Imports:** Backend must communicate with the AI service over versioned private HTTP APIs only.

