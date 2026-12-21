# EV-MASRE Backend — Durable Workflow & Worker Architecture

> **Phase / Task:** Backend Development Phase 1 — Task 6  
> **Status:** Proposed Design (No Kafka; Redis Streams + PostgreSQL Transactional Outbox)  
> **Date:** 2026-12-20

---

## 1. End-to-End Durable Processing Pipeline

```mermaid
flowchart LR
    Intake["API / Webhook Intake\n(Idempotency + Dedup)"] -->|"ACID TX"| PG[("PostgreSQL\nEntity + Outbox + Job")]
    PG -->|"Poll FOR UPDATE SKIP LOCKED"| Relay["Outbox Relay Worker"]
    Relay -->|"XADD"| Streams["Redis Streams\n(investigations, remediations, recovery, reports)"]
    Streams -->|"XREADGROUP"| Worker["Backend Worker\n(Consumer Group)"]
    Worker -->|"Checkpoint & Lease"| PG
    Worker -->|"Private /internal/v1"| AI["AI Service"]
    Worker -->|"XACK / DLQ"| Streams
    Worker -->|"PUBLISH progress"| PubSub["Redis Pub/Sub -> WebSocket"]
```

### Core Reliability Mechanics

1. **Ingestion & Deduplication:** Incoming alerts/incidents compute a deterministic `dedup_key` (e.g., hash of `(workspace_id, project_id, service, symptom_signature, bucket_window)`). Active duplicates update `incident_events` rather than spawning redundant AI investigations. HTTP `Idempotency-Key` prevents duplicate retries.
2. **Transactional Outbox:** Entity writes and corresponding `outbox_events` rows commit atomically in PostgreSQL. If the API crashes before reaching Redis, the event is still persisted.
3. **Outbox Relay → Redis Streams:** Relay polls pending `outbox_events` using `FOR UPDATE SKIP LOCKED`, publishes via `XADD`, and marks `published_at`. At-least-once delivery is guaranteed.
4. **Consumer Groups & Acknowledgements:** Workers read via `XREADGROUP` on dedicated streams (`stream:investigations`, `stream:remediations`, `stream:recovery`, `stream:reports`). Messages are `XACK`ed **only after** the resulting state change commits to PostgreSQL.
5. **Pending Job Recovery (`XAUTOCLAIM`):** On worker crash/restart, a periodic sweeper uses `XAUTOCLAIM` for entries idle past the visibility timeout (e.g., `120s`) and reconciles against PostgreSQL `job_records.locked_until`.
6. **Checkpointing:** Each multi-step job writes durable checkpoints to `job_records.checkpoint` (`submitted_to_ai`, `ai_completed`, `persisted`, `policy_evaluated`, `executed`, `verifying_recovery`) so restarts resume safely without repeating side effects.
7. **Retry Eligibility & Bounded Backoff:**
   - **Retryable:** Network timeouts, HTTP `408`/`429`/`502`/`503`/`504`, transient DB deadlock/serialization errors, AI `AgentError.retryable == True`.
   - **Non-retryable:** Validation errors (`400`/`422`), auth errors (`401`/`403`), policy denials, non-allowlisted actions, expired approvals, safety invariant violations.
   - **Schedule:** Bounded exponential backoff with full jitter (e.g., `base=2s`, `factor=2`, `cap=60s`, `max_attempts=3` for investigations; `max_attempts=1` for non-idempotent remediation actions unless connector guarantees idempotency).
8. **Dead-Letter Handling (DLQ):** Exhausted jobs transition `job_records.status = 'dlq'`, emit to `stream:dlq` for operator inspection, `XACK` the original entry, write an `audit_events` record, and alert SREs.
9. **Timeouts & Cancellation:**
   - AI investigations enforce `investigation_timeout_seconds` (default `45s` in `CoreIncidentPayload`, plus worker HTTP timeout buffer e.g. `+15s`).
   - Cooperative cancellation sets `investigations.status = 'cancelled'` (or `cancel_requested`) in PostgreSQL, checks before each checkpoint, and calls `POST /internal/v1/investigations/{trace_id}/cancel` best-effort.
10. **Real-Time Progress Updates:** After each durable DB commit, workers `PUBLISH` a minimal JSON notification to Redis channel `ws:ws_{workspace_id}` for WebSocket fan-out. Clients always re-sync authoritative state via REST.

---

## 2. Authoritative State Machines

Backend PostgreSQL is the **sole authority** for incident, approval, remediation, and recovery states. AI outputs are advisory inputs mapped onto Core states.

### 2.1 Incident State Machine

```mermaid
stateDiagram-v2
    [*] --> open
    open --> investigating : investigation queued/running
    investigating --> awaiting_approval : verified action proposed
    investigating --> needs_attention : inconclusive / rejected / failed
    investigating --> monitoring : no action needed
    awaiting_approval --> remediating : approved & policy allowed
    awaiting_approval --> needs_attention : rejected / expired / policy denied
    remediating --> verifying_recovery : connector succeeded
    remediating --> needs_attention : connector failed
    verifying_recovery --> resolved : recovery checks passed
    verifying_recovery --> needs_attention : recovery checks failed
    needs_attention --> investigating : retry / re-investigate
    needs_attention --> resolved : manual resolve (audited)
    monitoring --> resolved : baseline stable
    resolved --> [*]
```

### 2.2 Investigation State Machine (Reconciled with AI `CoreInvestigationResponse`)

| Backend State | Maps From AI `investigation_status` | Meaning |
| :--- | :--- | :--- |
| `queued` | — | Persisted in DB + outbox; waiting for worker |
| `running` | — | Worker claimed job & invoked `/internal/v1` |
| `completed` | `"completed"` | All 5 AI stages succeeded |
| `partial` | `"partial"` | Degraded Stage 1 or Verification Pass 2 failure; confidence capped |
| `inconclusive` | `"inconclusive"` | Valid early exit with zero evidence (`errors=[]`) |
| `failed` | `"failed"` | Unrecoverable AI/provider failure |
| `cancelled` | — | Cancelled by authorized operator |

### 2.3 Approval State Machine

`pending` → `approved` | `rejected` | `expired` | `cancelled` (all terminal; immutable once decided via `SELECT ... FOR UPDATE`).

### 2.4 Remediation State Machine

`proposed` → `awaiting_approval` → `approved` → `executing` → `verifying_recovery` → `succeeded`  
Failure / block branches: `blocked_by_policy`, `rejected`, `expired`, `execution_failed`, `recovery_failed`, `cancelled`.

### 2.5 Recovery Check State Machine

`pending` → `checking` → `passed` | `failed` | `inconclusive`.  
**Rule:** An incident **cannot** transition automatically to `resolved` unless the latest required `recovery_checks.status == 'passed'`.

---

## 3. Dependency Outage Behavior

| Unavailable Dependency | System Behavior | Data Loss Risk |
| :--- | :--- | :--- |
| **PostgreSQL** | API `/health/ready` returns `503`, rejects mutating writes. Workers stop claiming/acking jobs until DB recovers. | **None** (fail-closed) |
| **Redis** | API still commits incidents & `outbox_events` to PostgreSQL (`202` accepted if desired, or `503` on non-queued actions). Outbox relay pauses and catches up automatically when Redis returns. WebSocket updates pause safely. | **None** (durable in PG) |
| **AI Service (`/internal/v1`)** | Worker records retryable failure, applies bounded exponential backoff, degrades after max attempts to `failed` → incident `needs_attention` for manual SRE triage. Approvals & UI remain healthy. | **None** |
| **External Connector (remediation target)** | Pre-execution check fails cleanly or execution marks `execution_failed`; emits `audit_events`; **never** auto-retries non-idempotent mutations blindly. | **None** |

