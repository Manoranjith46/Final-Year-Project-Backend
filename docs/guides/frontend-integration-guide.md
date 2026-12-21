# Frontend Integration Guide (Phase 11)

> **Status:** The Next.js frontend repository is **not present** in `d:\Projects\Project` (only `AI` and `Backend` exist locally). Direct frontend code edits and production builds are therefore marked **BLOCKED**.

## Environment & Security Requirements
- Configure `NEXT_PUBLIC_API_BASE_URL` pointing **only** to the Core backend (`/api/v1`).
- **Never expose:** LLM keys, DB/Redis/Qdrant credentials, private `/internal/v1` AI URLs, or service tokens.
- Use short-lived in-memory Bearer access tokens + HttpOnly refresh cookie (`credentials: "include"`).
- **Live mode:** Never silently fall back to mock data when `/api/v1/*` requests fail; surface loading, empty, error, 401, and 403 states explicitly.

## Complete Screen-to-API Mapping

| Frontend Screen | Backend Endpoint(s) |
| --- | --- |
| Login / Session | `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me` |
| Workspaces / Projects | `/api/v1/workspaces`, `/api/v1/projects` |
| Integrations & Health | `/api/v1/integrations/providers`, `/api/v1/integrations` |
| Watches | `/api/v1/watches`, `.../start`, `.../stop`, `.../status`, `.../events` |
| Telemetry & Alerts | `/api/v1/telemetry/{logs,metrics,alerts,services/{id}/health}` |
| Incidents & Timeline | `/api/v1/incidents`, `.../events`, `.../evidence` |
| AI Investigations | `POST /api/v1/incidents/{id}/investigations`, `GET /api/v1/investigations/{id}/{status,evidence,hypotheses,diagnosis,verification}`, `POST .../retry` |
| AI Agents | `GET /api/v1/agents`, `/api/v1/agents/executions`, `/{agent_id}/status` |
| Policies | `/api/v1/policies`, `POST /api/v1/policies/evaluate` |
| Approvals | `/api/v1/approvals`, `.../{id}/approve`, `.../{id}/reject`, `.../{id}/status` |
| Remediations & Recovery | `/api/v1/remediations`, `.../{id}/execute`, `.../{id}/cancel`, `.../{id}/status`, `.../{id}/recovery` |
| Reports | `POST /api/v1/reports`, `GET /api/v1/reports`, `.../{id}`, `.../{id}/download`, `DELETE .../{id}` |
| Audit History | `GET /api/v1/audit/events`, `.../{event_id}`, `.../incidents/{incident_id}` |
| System Health & Realtime | `GET /api/v1/health`, `GET /api/v1/ready`, WebSocket `/api/v1/ws?workspace_id=...` |

