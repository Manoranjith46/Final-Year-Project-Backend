# Durable Workflows & Workers (Phase 7)

## Overview

Phase 7 implements the PostgreSQL-authoritative, Redis 7 Streams-backed asynchronous workflow runtime for EV-MASRE Core Backend.

- **No Kafka or Celery** — uses existing Redis 7 Streams (`XADD`, `XGROUP CREATE ... MKSTREAM`, `XREADGROUP`, `XACK`, `XPENDING`, `XAUTOCLAIM`).
- **PostgreSQL is authoritative** for durable job state, outbox events, leases, retries, checkpoints, and DLQ disposition.
- **At-least-once delivery** with idempotent handling via stable `message_id` and `job_id`.
- **Phase 8 boundary preserved** — `ai.investigation` jobs remain durably `queued` (`ai_investigation_deferred_to_phase_8`) and are never dispatched to an external AI service during Phase 7.

## Components

| Component | Module | Responsibility |
| --- | --- | --- |
| Message envelope & retry taxonomy | `ev_masre_core.workflows.contracts` | Versioned `JobMessageEnvelope` (`schema_version="1.0"`, `extra="forbid"`), `JobType`, `FailureCategory`, bounded exponential backoff with jitter |
| Job state machine & leases | `ev_masre_core.workflows.state_machine` | Valid transitions (`queued → running → succeeded/retrying/dlq`), lease expiry calculation, fencing check, worker consumer ID |
| Redis Streams transport | `ev_masre_core.workflows.streams` | Environment-prefixed stream names (`ev:{env}:{base}`), consumer groups starting at `0`, `XADD`, `XREADGROUP`, `XACK`, `XPENDING`, `XAUTOCLAIM` |
| Outbox dispatcher | `ev_masre_core.workflows.outbox` | Short DB claim via `FOR UPDATE SKIP LOCKED`, `XADD` outside DB tx, retry backoff on failure, `reconcile_stranded_jobs()` |
| Durable watch scheduler | `ev_masre_core.workflows.scheduler` | Due active watch discovery, duplicate in-flight prevention, atomic `job_records` + `outbox_events` creation |
| Recovery coordinator | `ev_masre_core.workflows.recovery` | Requeues/DLQs expired PostgreSQL leases and reclaims idle Redis PEL entries via `XAUTOCLAIM` |
| Handler registry | `ev_masre_core.workflows.handlers` | Strict allowlist mapping `JobType` to typed async callables; no dynamic code execution |
| Worker runtime | `ev_masre_core.workflows.worker` | Concurrency semaphore, per-job deadline, lease fencing, ack **only after** durable DB disposition, graceful shutdown |
| Standalone entrypoint | `ev_masre_core.worker_main` | Independent process invoked via `python -m ev_masre_core.worker_main` |
| Realtime WebSocket | `ev_masre_core.api.v1.ws` | `GET /api/v1/ws` with Origin check, Bearer JWT auth, active workspace membership check, bounded frame size, Redis Pub/Sub relay |

## Running the Worker Locally

```bash
# Start shared infrastructure (from AI repo)
docker compose -f ../AI/compose.yaml up -d postgres redis

# Run Core API + Worker via Backend compose.yaml
docker compose up --build core-api core-worker

# Or run worker directly with uv
uv run python -m ev_masre_core.worker_main
```

## Opt-In Redis Streams Integration Test

```bash
TEST_REDIS_URL=redis://localhost:6379/15 uv run pytest -m redis_integration
```

The integration test creates a unique `ev:test:isolated:<uuid>` stream and deletes only that key on teardown — it never calls `FLUSHDB` or `FLUSHALL`.

