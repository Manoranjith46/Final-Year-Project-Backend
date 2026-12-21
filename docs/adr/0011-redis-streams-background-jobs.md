# ADR-0011: Redis Streams for Background Job Transport

- **Status:** Accepted (Architecture Constraint)
- **Date:** 2026-12-20

## Context
Backend workers need reliable asynchronous job delivery, consumer groups, pending-entry recovery, rate limiting, and WebSocket pub/sub without introducing heavy broker infrastructure.

## Decision
Use **Redis 7 (`redis:7-alpine` with AOF enabled)** and **Redis Streams** consumer groups for background job transport, pub/sub notifications, and temporary coordination. Do **not** introduce Kafka.

## Alternatives Considered
- **Apache Kafka:** Rejected by hard constraint #11 as disproportionate operational complexity for EV-MASRE's scale.
- **RabbitMQ / Celery:** Rejected to avoid extra broker/framework dependencies when Redis 7 is already provisioned.

## Consequences
- **Positive:** Reuses existing `AI/compose.yaml` Redis container, supports consumer groups and `XAUTOCLAIM`, low operational footprint.
- **Negative:** Redis is never treated as the sole durable record; must be paired with the PostgreSQL transactional outbox (ADR-0012).

## Compatibility
Implements hard constraints #8, #9, and #11.

