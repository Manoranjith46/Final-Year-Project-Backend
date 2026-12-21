# EV-MASRE Backend — Security Architecture

> **Phase / Task:** Backend Development Phase 1 — Task 7  
> **Status:** Proposed Security Baseline  
> **Date:** 2026-12-20

---

## 1. Authentication & Session Security

- **Password hashing:** **Argon2id** (memory-hard, salted per user; parameters tuned for backend container memory budget). Plaintext passwords are never logged or persisted.
- **JWT access tokens:** Short-lived (`15 min` proposed), signed with asymmetric key (`EdDSA`/`RS256` in prod; HS256 with high-entropy secret permitted only in isolated local dev). Carry `sub`, `jti`, `iat`, `exp`, `iss`, `aud`.
- **Rotating refresh tokens:** Opaque cryptographically random tokens (`>= 256-bit` entropy), stored **hashed (SHA-256)** in `user_sessions`, grouped by `family_id`. Reuse of a previously rotated token immediately revokes the entire `family_id` and emits a security audit event.
- **Logout & revocation:** Marks `user_sessions.revoked_at` in PostgreSQL; optional short-TTL Redis denylist for immediate access-token invalidation if required.

---

## 2. Authorization & Tenant Isolation

- **RBAC:** Roles (`admin`, `lead`, `operator`, `approver`, `auditor`, `viewer`) map to granular permissions (`incident:read`, `incident:create`, `investigation:trigger`, `approval:decide`, `remediation:execute`, `policy:manage`, `audit:read`).
- **Workspace/project scoping:** Every database query in repositories requires an explicit `workspace_id` predicate verified against active `workspace_members` (and `project_members` where applicable). Cross-tenant resource access returns `404 Not Found`.
- **Separation of duties:** Policy optionally enforces `approver_id != incident_creator_id` / quorum > 1 for `high` risk remediations.

---

## 3. Service-to-Service & Network Boundaries

- **Private AI boundary:** The AI service (`/internal/v1`) sits on an internal Docker/private network with **no public ingress**.
- **Service authentication:** Backend workers authenticate to `/internal/v1` using a dedicated high-entropy service token rotated via env/secrets manager (or **mTLS** in staging/prod).
- **Loopback dev binding:** Preserves `AI/compose.yaml` convention of binding dev database/cache/vector ports strictly to `127.0.0.1`.

---

## 4. Credential Protection & Secret Redaction

- **At-rest encryption:** Integration credentials stored in `integration_credentials` using AEAD (**AES-256-GCM**) with a master key injected exclusively via environment/secrets manager (never hardcoded or stored in DB). Records store `key_version` and `nonce` to support zero-downtime key rotation.
- **In-memory minimization:** Credentials are decrypted only inside the worker adapter immediately before an outbound call and never attached to domain objects or responses.
- **Redaction:** Structured JSON runtime logs and API error envelopes apply recursive key-based redaction (`authorization`, `api_key`, `token`, `secret`, `password`, `cookie`, `credential`) plus regex scrubbing aligned with AI's `scrub_secrets()` (`gsk_`, `sk-`, `AIza`, Bearer tokens).

---

## 5. Inbound Protection: Webhooks, Rate Limits & Validation

- **Webhook signature validation:** HMAC-SHA256 verification over raw request body using constant-time comparison (`hmac.compare_digest`).
- **Replay protection:** Require webhook timestamp header within a strict skew window (e.g., `±5 min`) and deduplicate delivery IDs via `idempotency_keys` / Redis TTL.
- **Rate limiting:** Per-IP and per-user/workspace sliding-window counters in Redis (stricter limits on `/auth/login`, `/auth/refresh`, `/webhooks/*`, and investigation triggers).
- **Request/response validation:** Strict Pydantic v2 schemas (`extra="forbid"` on intake/AI-gateway contracts) with bounded request body sizes, pagination caps (`max=200`), and response schema validation on `/internal/v1`.

---

## 6. SSRF, Prompt Injection & Evidence Integrity

- **SSRF protection (external connector URLs):**
  - Allow only `http`/`https` schemes (HTTPS required in `prod`).
  - Resolve DNS and block loopback (`127.0.0.0/8`, `::1`), link-local/cloud metadata (`169.254.169.254`), and RFC1918 private ranges unless explicitly allowlisted for local dev/staging connectors.
  - Disable automatic HTTP redirects (`follow_redirects=False`), matching AI's `ResilientAsyncHttpClient`.
  - Reject embedded URL userinfo (`user:pass@host`).
- **Prompt injection resilience:**
  - Telemetry logs, commit messages, PR descriptions, and retrieved runbooks are treated as **untrusted data**, never instructions.
  - Deterministic backend policy & allowlist enforcement ensures even a fully prompt-injected LLM cannot authorize, modify, or execute an unapproved command.
- **Evidence provenance & citation validation:**
  - Backend validates that every `supporting_evidence_id` referenced by a diagnosis exists in the persisted `evidence_catalog` for that investigation before surfacing an approval request.

---

## 7. Security Headers, Observability & Safe Testing

- API middleware sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, strict CORS allowlist (never `*` with credentials).
- Audit every login failure, token reuse, RBAC denial, credential rotation, policy decision, approval decision, and remediation attempt in append-only `audit_events`.
- **Safe isolated dev testing:** All automated tests run offline with mocked connectors/AI or isolated ephemeral containers. Never point dev tests at real production clusters, repos, or credentials.

