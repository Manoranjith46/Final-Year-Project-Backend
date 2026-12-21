# EV-MASRE Backend — Data Ownership & Storage Boundaries

> **Phase / Task:** Backend Development Phase 1 — Task 5  
> **Status:** Proposed Baseline  
> **Date:** 2026-12-20

---

## 1. Authoritative Ownership Matrix

| Data Category | Authoritative Store | Owner Service | Secondary / Ephemeral Copy | Never Stored In |
| :--- | :--- | :--- | :--- | :--- |
| **Users, roles, sessions, RBAC** | PostgreSQL 17 | Backend (`auth/`) | Short-lived revoked-token cache (optional Redis) | Qdrant, AI service |
| **Workspaces, projects, membership** | PostgreSQL 17 | Backend (`workspaces/`) | None (queried authoritatively) | Qdrant (only `tenant_id` payload tag for filtering) |
| **Integration configs & encrypted creds** | PostgreSQL 17 | Backend (`integrations/`) | Decrypted in worker RAM only during call | Logs, Redis, AI service responses |
| **Incidents, events, evidence facts** | PostgreSQL 17 | Backend (`incidents/`) | WebSocket notification payloads (Redis Pub/Sub) | Redis-only persistence |
| **Investigations, agent metadata, diagnoses, verification** | PostgreSQL 17 | Backend (`investigations/`) | AI service returns transient JSON over `/internal/v1` | Redis-only persistence |
| **Policies, policy decisions, approvals** | PostgreSQL 17 | Backend (`policy/`) | None | AI service, Redis-only |
| **Remediation actions & recovery checks** | PostgreSQL 17 | Backend (`remediation/`) | None | AI service |
| **Reports & immutable audit events** | PostgreSQL 17 | Backend (`reports/`) | Optional object storage blob URI (future) | Redis |
| **Outbox events, job states, idempotency** | PostgreSQL 17 | Backend (`workflows/`) | Redis Streams carries transient delivery envelope | — |
| **Background job queue transport** | Redis 7 (Streams) | Backend (`workers/`) | Rebuilt from PostgreSQL `outbox_events` / `job_records` if Redis is flushed | — |
| **Real-time WS notifications & rate limits** | Redis 7 (Pub/Sub, counters) | Backend (`api/ws/`) | Ephemeral; clients re-sync from PostgreSQL REST API | PostgreSQL |
| **Knowledge docs & vector embeddings** | Qdrant 1.20.4 | **AI Service** (`ev_masre_ai`) | Optional local `SqliteVectorStore` in AI dev/tests | **PostgreSQL (no `pgvector` duplication)** |
| **Raw external telemetry / VCS history** | External systems (Prometheus, Loki, GitHub) | External owners | Bounded snapshots persisted as evidence facts only | Full time-series mirror in PostgreSQL |

---

## 2. Failure & Recovery Guarantees

- **Redis flushed or restarted:** No durable incident, investigation, approval, remediation, or audit record is lost. Outbox relay republishes pending `outbox_events` and reconciles incomplete `job_records`.
- **Qdrant unavailable:** Core backend continues accepting incidents, serving dashboards, handling approvals, and auditing. AI `KnowledgeAgent` degrades gracefully (`partial` / `no_data`) without corrupting PostgreSQL.
- **PostgreSQL unavailable:** Backend API fails readiness (`/health/ready` → `503`), stops accepting mutating writes, and workers pause acking/claiming until DB recovers.

