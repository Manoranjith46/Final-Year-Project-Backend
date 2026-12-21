# EV-MASRE Backend — Phase 7 Readiness Assessment

> **Phase:** Transition from Phase 6 (Watch, Telemetry & Incidents) → Phase 7 (Durable Workflows & Workers)  
> **Status:** **READY FOR PHASE 7** (Pending Owner Review & Live Docker Verification)  
> **Date:** 2026-12-20

---

## 1. Readiness Verdict

Watch configuration, bounded single-iteration monitoring, telemetry normalization/read APIs, signed webhook intake, deterministic rule detection, scoped incident deduplication, incident lifecycle APIs, evidence bundling, and atomic pending outbox creation are complete and offline-verified (**90.14%** coverage, 58 passed, strict Mypy clean, Ruff clean).

---

## 2. Proposed Phase 7 Task List (Do Not Execute Yet)

1. Implement outbox relay worker polling `outbox_events` (`FOR UPDATE SKIP LOCKED`) and publishing to Redis Streams (`XADD`).
2. Implement separate backend worker process (`worker_main.py`) with Redis Streams consumer groups (`XREADGROUP`/`XACK`).
3. Implement pending-entry recovery (`XAUTOCLAIM`), durable `job_records` checkpoints, bounded exponential backoff, and DLQ (`stream:dlq`).
4. Wire active watch execution invoking `MonitoringRunner.run_once` safely under worker leases.
5. Implement Redis Pub/Sub progress notifications and WebSocket fan-out endpoint (`/api/v1/ws`).
6. Add offline worker/retry/DLQ unit tests and opt-in Redis Streams/PostgreSQL integration tests.
7. Update documentation, `README.md`, and `Logs.md`.

