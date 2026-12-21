# EV-MASRE Backend — Public & Private API Contract Review

> **Phase / Task:** Backend Development Phase 1 — Task 4  
> **Status:** Provisional Baseline (Pending `EV-MASRE_API_Architecture_Specification_v1.docx` & Frontend Repo Access)  
> **Date:** 2026-12-20

---

## 1. Source Availability Notice

> [!IMPORTANT]
> `EV-MASRE_API_Architecture_Specification_v1.docx` and the Next.js Frontend repository were **not accessible** in the local workspace (`d:/Projects/`). Consequently:
> - **Public API (`/api/v1`)** paths and schemas below are **provisional** designs covering every required endpoint group named in the Phase 1 specification. They must be reconciled line-by-line once `EV-MASRE_API_Architecture_Specification_v1.docx` and the Frontend API client are supplied.
> - **AI–Core Python contracts** (`CoreIncidentPayload`, `CoreInvestigationResponse`, `EvidenceRecord`, `RecommendedAction`, `VerificationVerdict`, etc.) are **directly verified** from `AI/src/ev_masre_ai/`.
> - **Private AI HTTP service (`/internal/v1`)** endpoints are **planned** and do **not** exist in the AI repository today.

---

## 2. API Prefixes & Versioning

| Surface | Prefix | Audience | Auth Mechanism | Transport |
| :--- | :--- | :--- | :--- | :--- |
| **Public Control-Plane API** | `/api/v1` | Next.js Frontend, authorized SRE tools | JWT Bearer access token (+ rotating refresh token) | HTTPS REST (JSON) |
| **Public Real-Time Stream** | `/api/v1/ws` | Next.js Frontend | Short-lived ticket / Bearer auth + workspace scope | WSS (WebSocket) |
| **Inbound Alert Webhooks** | `/api/v1/webhooks` | Alertmanager / monitoring providers | HMAC-SHA256 signature + timestamp replay window | HTTPS POST |
| **Private AI Service API** | `/internal/v1` | Core Backend workers **only** (never public) | Service-to-service token (or mTLS in prod) | Private HTTP/HTTPS |

Breaking changes require a new major path prefix (`/api/v2` or `/internal/v2`). Non-breaking additive optional fields are permitted within `v1`.

---

## 3. Cross-Cutting API Conventions

### 3.1 Consistent Error Envelope (Proposed)

All non-2xx responses return a single predictable JSON structure:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Human-readable, secret-scrubbed summary.",
    "details": {},
    "request_id": "req_01J...",
    "correlation_id": "corr_01J...",
    "timestamp": "2026-12-20T06:30:00Z"
  }
}
```

Standard HTTP status code mapping:
- `200 OK` — Synchronous read/update succeeded.
- `201 Created` — Resource created synchronously.
- `202 Accepted` — Asynchronous job durably persisted (includes `job_id`, `status_url`, `correlation_id`).
- `204 No Content` — Deletion/revocation succeeded.
- `400 Bad Request` — Malformed syntax or invalid domain transition.
- `401 Unauthorized` — Missing, expired, or invalid credentials/token.
- `403 Forbidden` — Authenticated but lacking role permission or workspace/project scope.
- `404 Not Found` — Resource absent (or intentionally masked across tenant boundary).
- `409 Conflict` — Deduplication/idempotency mismatch, stale state, or concurrent approval decision.
- `422 Unprocessable Content` — Schema validation failure.
- `429 Too Many Requests` — Rate limit exceeded (with `Retry-After` header).
- `500 Internal Server Error` — Scrubbed unexpected error (never leaks stack traces or secrets).
- `502 / 503 / 504` — Upstream dependency unavailable or timed out.

### 3.2 Request & Correlation IDs

- Every request accepts (or generates) `X-Request-ID` (per HTTP hop) and `X-Correlation-ID` (end-to-end across API → outbox → Redis Stream → Worker → AI `/internal/v1` `trace_id`).
- Both headers are echoed in every HTTP response and written into structured JSON logs and audit events.

### 3.3 Pagination (Proposed)

- Cursor-based pagination preferred for high-volume timelines (`incidents`, `audit`, `events`, `telemetry`):
  - Query: `?limit=50&cursor=<opaque>` (default `50`, max `200`).
  - Response: `{ "items": [...], "next_cursor": "..." | null, "has_more": true | false }`.
- Stable ordering guaranteed by `(created_at DESC, id DESC)`.

### 3.4 Idempotency

- Mutating endpoints that trigger workflows (`POST /incidents`, `POST /investigations`, `POST /approvals/{id}/decision`, `POST /remediations`) accept `Idempotency-Key` header.
- Scoped by `(workspace_id, route, actor_id, idempotency_key)` with a stored request-body SHA-256 hash.
  - Same key + same payload → returns original `202`/`200` response.
  - Same key + different payload → `409 Conflict`.

### 3.5 Asynchronous `202 Accepted` Pattern

Long-running operations (AI investigations, remediation execution, recovery checks, report generation) commit state + transactional outbox atomically in PostgreSQL and return `202 Accepted`:

```json
{
  "job_id": "uuid",
  "resource_id": "uuid",
  "status": "queued",
  "status_url": "/api/v1/workspaces/{workspace_id}/investigations/{investigation_id}",
  "correlation_id": "corr_01J..."
}
```

### 3.6 WebSocket Responsibilities (`/api/v1/ws`)

- **Purpose:** One-way server-to-client real-time progress notifications (incident created/updated, investigation stage transitions, approval requested/decided, remediation progress, recovery result).
- **Authoritative state rule:** WebSocket messages are **notifications only**, backed by Redis Pub/Sub. Clients reconcile authoritative state via REST `GET` on connect/reconnect.
- **Scoping:** Connections subscribe only to authorized `(workspace_id, project_id)` channels. No raw secrets or unrestricted telemetry dumps are broadcast.

### 3.7 Authorization & Multi-Tenant Scoping

- Every business resource endpoint is scoped to `workspace_id` (and `project_id` where applicable).
- Backend enforces RBAC + explicit membership check on **every** query; never trust client-supplied `tenant_id` / `workspace_id` alone without verifying membership.
- Cross-tenant resource lookups return `404 Not Found` (preventing ID enumeration).

---

## 4. Known Inconsistencies & Reconciliation Items

| # | Area | Finding | Required Action |
| :---: | :--- | :--- | :--- |
| 1 | **Endpoint paths & exact fields** | `EV-MASRE_API_Architecture_Specification_v1.docx` unavailable locally | Diff [endpoint-inventory.md](endpoint-inventory.md) against v1 spec once provided |
| 2 | **Illustrative ports** | AI `compose.yaml` defines `5432` (PG), `6379` (Redis), `6333` (Qdrant). API (`8000`), AI HTTP (`8100`), Frontend (`3000`) are illustrative only | Confirm port allocation across compose & frontend env vars |
| 3 | **State naming alignment** | AI returns `investigation_status` (`completed`, `partial`, `inconclusive`, `failed`) and `verification_verdict` (`verified`, `partially_verified`, `rejected`, `inconclusive`), while Core also tracks queued/running/cancelled workflow states | Reconciled in [durable-workflow-design.md](../architecture/durable-workflow-design.md) |
| 4 | **`total_usage` ambiguity** | AI `CoreInvestigationResponse.total_usage` aggregates external LLM tokens + local regex embedding tokens | Agree on optional split fields (`external_llm_usage`, `local_embedding_usage`) in future contract revision |
| 5 | **AI transport mismatch** | AI repo currently exposes in-process `CoreWorkflowAdapter`, while Backend requires private HTTP `/internal/v1` | Plan thin FastAPI wrapper in AI repo (Phase 2/3 dependency) |
| 6 | **Frontend auth/token shape** | Next.js repo unavailable locally; cannot verify whether cookies or Bearer headers are expected | Verify against frontend API client before Phase 3 auth implementation |

---

## 5. Related Documents

- Full endpoint directory: [endpoint-inventory.md](endpoint-inventory.md)
- Verified AI–Core contract & planned HTTP envelope: [ai-core-integration-contract.md](ai-core-integration-contract.md)

