# ADR-0007: Separate Backend API and Worker Processes

- **Status:** Proposed (Pending Phase 1 Approval)
- **Date:** 2026-12-20

## Context
Incident investigations, LLM calls, remediation execution, recovery checks, and report generation are long-running I/O-bound tasks (seconds to minutes) that must survive HTTP disconnects and API restarts without blocking user-facing endpoints.

## Decision
Run **two separate processes** from the same `ev_masre_core` codebase:
1. `main.py` — FastAPI API process (fast request/response, `202 Accepted`, WebSocket fan-out).
2. `worker_main.py` — Background worker process (outbox relay + Redis Streams consumer groups).

## Alternatives Considered
- **FastAPI `BackgroundTasks`:** Rejected because in-process tasks are lost on crash/restart and lack retries, backpressure, and DLQ tracking.

## Consequences
- **Positive:** Resilient async execution, independent scaling, clear failure isolation.
- **Negative:** Requires coordinating two processes in Docker Compose and implementing graceful shutdown + health checks for both.

## Compatibility
Directly implements hard constraint #2.

