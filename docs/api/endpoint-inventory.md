# EV-MASRE Backend — Complete Endpoint Inventory

> **Phase / Task:** Backend Development Phase 1 — Task 4  
> **Status:** Provisional Inventory — Pending reconciliation with `EV-MASRE_API_Architecture_Specification_v1.docx` and Frontend repo.  
> **Date:** 2026-12-20

All 15 required endpoint groups are cataloged below. **No endpoints are implemented yet.**

Notation:
- `Auth`: `Public`, `JWT` (access token), `Webhook` (HMAC signature), `Service` (private AI service token).
- `Scope`: `Global`, `Workspace` (`ws`), `Project` (`proj`), `Internal`.
- `Idemp`: Whether `Idempotency-Key` is required/supported.

---

## 1. Authentication (`/api/v1/auth`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/register` | Public (if enabled) | Global | `201` | Register user account (disabled/invite-only configurable) |
| `POST` | `/api/v1/auth/login` | Public | Global | `200` | Authenticate credentials; issue JWT access + rotating refresh token |
| `POST` | `/api/v1/auth/refresh` | Refresh Token | Global | `200` | Rotate refresh token and issue new access token |
| `POST` | `/api/v1/auth/logout` | JWT | Global | `204` | Revoke active session / refresh token family |
| `GET` | `/api/v1/auth/me` | JWT | Global | `200` | Return authenticated user profile & workspace memberships |

## 2. Workspaces & Projects (`/api/v1/workspaces`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/workspaces` | JWT | Global | `200` | List workspaces accessible to user |
| `POST` | `/api/v1/workspaces` | JWT | Global | `201` | Create workspace (creator becomes owner/admin) |
| `GET` | `/api/v1/workspaces/{ws_id}` | JWT | `ws` | `200` | Get workspace metadata |
| `PATCH` | `/api/v1/workspaces/{ws_id}` | JWT (admin) | `ws` | `200` | Update workspace settings |
| `GET` | `/api/v1/workspaces/{ws_id}/members` | JWT | `ws` | `200` | List workspace members & roles |
| `POST` | `/api/v1/workspaces/{ws_id}/members` | JWT (admin) | `ws` | `201` | Add/invite member with explicit role |
| `DELETE` | `/api/v1/workspaces/{ws_id}/members/{user_id}` | JWT (admin) | `ws` | `204` | Remove member |
| `GET` | `/api/v1/workspaces/{ws_id}/projects` | JWT | `ws` | `200` | List projects in workspace |
| `POST` | `/api/v1/workspaces/{ws_id}/projects` | JWT (admin/lead) | `ws` | `201` | Create project |
| `GET` | `/api/v1/workspaces/{ws_id}/projects/{proj_id}` | JWT | `proj` | `200` | Get project metadata |
| `PATCH` | `/api/v1/workspaces/{ws_id}/projects/{proj_id}` | JWT (admin/lead) | `proj` | `200` | Update project config |

## 3. Integrations & Connectors (`/api/v1/workspaces/{ws_id}/integrations`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/workspaces/{ws_id}/integrations` | JWT | `ws` | `200` | List configured integrations (secrets **never** returned) |
| `POST` | `/api/v1/workspaces/{ws_id}/integrations` | JWT (admin) | `ws` | `201` | Register integration & encrypt credentials at rest |
| `GET` | `/api/v1/workspaces/{ws_id}/integrations/{int_id}` | JWT | `ws` | `200` | Get integration metadata & health status |
| `PATCH` | `/api/v1/workspaces/{ws_id}/integrations/{int_id}` | JWT (admin) | `ws` | `200` | Update settings or rotate encrypted credentials |
| `DELETE` | `/api/v1/workspaces/{ws_id}/integrations/{int_id}` | JWT (admin) | `ws` | `204` | Disable/remove integration |
| `POST` | `/api/v1/workspaces/{ws_id}/integrations/{int_id}/test` | JWT (admin) | `ws` | `202` | Async SSRF-safe connectivity check |
| `POST` | `/api/v1/webhooks/{integration_id}` | Webhook (HMAC) | `ws` | `202` | Receive signed external alert webhook (replay-protected) |

## 4. Watches (`/api/v1/workspaces/{ws_id}/projects/{proj_id}/watches`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `.../watches` | JWT | `proj` | `200` | List watch sessions & checkpoints |
| `POST` | `.../watches` | JWT (operator) | `proj` | `201` | Create/start watch session |
| `GET` | `.../watches/{watch_id}` | JWT | `proj` | `200` | Get watch status & latest checkpoint |
| `PATCH` | `.../watches/{watch_id}` | JWT (operator) | `proj` | `200` | Pause/resume/update watch config |
| `DELETE` | `.../watches/{watch_id}` | JWT (operator) | `proj` | `204` | Stop/delete watch |

## 5. Telemetry (`/api/v1/workspaces/{ws_id}/projects/{proj_id}/telemetry`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `.../telemetry/metrics` | JWT | `proj` | `200` | Query read-only metric series for project services |
| `GET` | `.../telemetry/logs` | JWT | `proj` | `200` | Query secret-scrubbed read-only logs |
| `POST` | `.../telemetry/ingest` | JWT / Webhook | `proj` | `202` | Optional bounded OTLP JSON snapshot intake |

## 6. Incidents & Evidence (`/api/v1/workspaces/{ws_id}/projects/{proj_id}/incidents`)

| Method | Path | Auth | Scope | Idemp | Status | Purpose |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `GET` | `.../incidents` | JWT | `proj` | No | `200` | List incidents (cursor-paginated, filterable by state/severity/service) |
| `POST` | `.../incidents` | JWT (operator) | `proj` | Yes | `202` | Create incident, persist event + outbox, queue triage |
| `GET` | `.../incidents/{inc_id}` | JWT | `proj` | No | `200` | Get incident detail & current state |
| `PATCH` | `.../incidents/{inc_id}` | JWT (operator) | `proj` | No | `200` | Update non-terminal metadata (severity/assignee/labels) |
| `GET` | `.../incidents/{inc_id}/events` | JWT | `proj` | No | `200` | List chronological incident timeline events |
| `GET` | `.../incidents/{inc_id}/evidence` | JWT | `proj` | No | `200` | List provenance-backed evidence records & bundles |
| `POST` | `.../incidents/{inc_id}/resolve` | JWT (operator) | `proj` | Yes | `200`/`409` | Manual close (enforces recovery check / reason audit) |

## 7. Investigations (`/api/v1/workspaces/{ws_id}/projects/{proj_id}/investigations`)

| Method | Path | Auth | Scope | Idemp | Status | Purpose |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `POST` | `.../incidents/{inc_id}/investigations` | JWT (operator) | `proj` | Yes | `202` | Trigger async AI investigation via outbox |
| `GET` | `.../investigations` | JWT | `proj` | No | `200` | List investigations (paginated) |
| `GET` | `.../investigations/{inv_id}` | JWT | `proj` | No | `200` | Get investigation status, verdict, confidence, hypotheses, actions |
| `POST` | `.../investigations/{inv_id}/cancel` | JWT (operator) | `proj` | Yes | `202` | Request cooperative cancellation of active run |

## 8. Agents (`/api/v1/workspaces/{ws_id}/investigations/{inv_id}/agents`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `.../agents` | JWT | `ws` | `200` | List per-agent execution metadata (`telemetry`, `code_change`, `knowledge`, `diagnosis`, `verification`) |
| `GET` | `.../agents/{agent_name}` | JWT | `ws` | `200` | Get individual agent status, duration, usage, warnings, scrubbed errors |

## 9. Approvals (`/api/v1/workspaces/{ws_id}/approvals`)

| Method | Path | Auth | Scope | Idemp | Status | Purpose |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `GET` | `.../approvals` | JWT | `ws` | No | `200` | List approval requests (filterable by `pending`, `approved`, `rejected`, `expired`) |
| `GET` | `.../approvals/{app_id}` | JWT | `ws` | No | `200` | Get approval details, exact action params hash, evidence summary, expiry |
| `POST` | `.../approvals/{app_id}/decision` | JWT (approver) | `ws` | Yes | `202`/`409` | Submit `approve` or `reject` bound to exact params hash & non-expired TTL |

## 10. Remediations & Recovery (`/api/v1/workspaces/{ws_id}/remediations`)

| Method | Path | Auth | Scope | Idemp | Status | Purpose |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `GET` | `.../remediations` | JWT | `ws` | No | `200` | List remediation actions & execution statuses |
| `GET` | `.../remediations/{rem_id}` | JWT | `ws` | No | `200` | Get remediation detail, policy decision, attempts, recovery checks |
| `POST` | `.../remediations/{rem_id}/execute` | JWT (approver/op) | `ws` | Yes | `202`/`403` | Queue execution **only** if approved, unexpired, allowlisted, and policy passes |
| `GET` | `.../remediations/{rem_id}/recovery-checks` | JWT | `ws` | No | `200` | List post-remediation recovery verification results |

## 11. Reports (`/api/v1/workspaces/{ws_id}/reports`)

| Method | Path | Auth | Scope | Idemp | Status | Purpose |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `GET` | `.../reports` | JWT | `ws` | No | `200` | List generated incident reports |
| `POST` | `.../incidents/{inc_id}/reports` | JWT (operator) | `ws` | Yes | `202` | Queue automated incident report generation |
| `GET` | `.../reports/{report_id}` | JWT | `ws` | No | `200` | Retrieve structured report metadata/body |
| `GET` | `.../reports/{report_id}/download` | JWT | `ws` | No | `200` | Export report (e.g., Markdown/JSON/PDF — format TBD) |

## 12. Audit (`/api/v1/workspaces/{ws_id}/audit-events`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `.../audit-events` | JWT (auditor/admin) | `ws` | `200` | Query immutable, cursor-paginated audit trail |
| `GET` | `.../audit-events/{event_id}` | JWT (auditor/admin) | `ws` | `200` | Retrieve single audit record |

*(Audit records are strictly append-only; no `PUT`/`PATCH`/`DELETE` endpoints exist.)*

## 13. Policies (`/api/v1/workspaces/{ws_id}/policies`)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `.../policies` | JWT | `ws` | `200` | List deterministic remediation & approval policies |
| `POST` | `.../policies` | JWT (admin) | `ws` | `201` | Create policy rule (allowlist / risk tier / approval quorum) |
| `PATCH` | `.../policies/{policy_id}` | JWT (admin) | `ws` | `200` | Update policy rule (audited) |
| `GET` | `.../policy-decisions` | JWT | `ws` | `200` | Inspect recorded policy evaluation decisions |

## 14. System Health & Observability (`/api/v1/system/*` — **Phase 2 Implemented**)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/system/health` | Public (internal/LB) | Global | `200` | Process liveness probe (no DB/Redis calls; implemented in Phase 2) |
| `GET` | `/api/v1/system/readiness` | Public (internal/LB) | Global | `200`/`503` | Readiness probe (bounded PostgreSQL `SELECT 1` + Redis `PING`; implemented in Phase 2) |

*(Note: Phase 1 provisionally listed `/health/live`, `/health/ready`, and `/api/v1/health` before the authoritative Phase 2 specification established `/api/v1/system/health` and `/api/v1/system/readiness`.)*

## 15. Internal AI Service Endpoints (`/internal/v1` — **Planned, NOT Implemented in AI Repo**)

| Method | Path | Auth | Scope | Status | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/internal/v1/health` | Service | Internal | `200` | AI service liveness/readiness & active provider capability flags |
| `POST` | `/internal/v1/investigations` | Service | Internal | `202` or `200` | Submit `CoreIncidentPayload`; receive `CoreInvestigationResponse` (async job preferred for long runs) |
| `GET` | `/internal/v1/investigations/{trace_id}` | Service | Internal | `200` | Retrieve async investigation status/result (if async mode adopted) |
| `POST` | `/internal/v1/investigations/{trace_id}/cancel` | Service | Internal | `202` | Best-effort cooperative cancellation |
| `POST` | `/internal/v1/knowledge/sync` | Service | Internal | `202` | Trigger incremental RAG runbook indexing into AI-owned Qdrant |

