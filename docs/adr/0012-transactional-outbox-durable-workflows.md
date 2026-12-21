# ADR-0012: Transactional Outbox and Durable Workflows

- **Status:** Proposed (Pending Phase 1 Approval)
- **Date:** 2026-12-20

## Context
Publishing to Redis Streams directly inside an HTTP handler creates a dual-write hazard: if Redis is down or the process crashes after committing to PostgreSQL, jobs are silently lost; if published before commit, workers may process rolled-back incidents.

## Decision
Use a **PostgreSQL transactional outbox** (`outbox_events`) plus durable `job_records` checkpoints and `idempotency_keys`. Business mutations and outbox rows commit in one ACID transaction; a relay polls pending rows (`FOR UPDATE SKIP LOCKED`), publishes via `XADD`, and workers `XACK` only after committing results.

## Alternatives Considered
- **Direct Redis publish after DB commit:** Rejected due to silent job loss on crash/transient Redis outage.
- **Distributed 2PC:** Rejected as unsupported across PostgreSQL and Redis and overly complex.

## Consequences
- **Positive:** Eliminates lost incidents and reduces duplicate executions; survives Redis restarts cleanly.
- **Negative:** Slight polling latency and requires periodic cleanup of published outbox rows.

## Compatibility
Reinforces hard constraints #7, #8, and #9.

