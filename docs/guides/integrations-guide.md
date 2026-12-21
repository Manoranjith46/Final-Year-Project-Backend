# EV-MASRE Core Backend — External Integrations & Connector Guide (Phase 5)

---

## 1. Architecture & Ownership Boundary

- **Core Backend owns:** Integration metadata, workspace/project resource scoping, READ/ACTION permission definitions, AES-256-GCM encrypted credentials, SSRF destination policy, connection tests, and audit trails.
- **AI Service owns:** Its 5-agent workflow, Qdrant vector DB, and existing AI-side adapters (`ev_masre_ai`). Core Backend **never** imports `ev_masre_ai`. Phase 8 will reconcile runtime data flow over the private `/internal/v1` API.
- **Phase 5 scope:** Strictly **read-only** connectivity. ACTION permissions (`service:restart`, `deployment:rollback`) exist as metadata only and are blocked by `reject_action_execution()`.

---

## 2. Provider Capability Matrix

| Provider | Status | Implemented Capabilities | Auth Supported | Required Read Perm | Offline Verification | Local / Live Verification |
| :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| **Prometheus** | **Implemented (MVP)** | `connection_test`, `metrics_query`, `resource_metadata` | `none`, `bearer_token`, `basic_auth` | `metrics:read` | **PASS** (MockTransport) | **NOT RUN** (no live service) |
| **Grafana Loki** | **Implemented (MVP)** | `connection_test`, `logs_query` | `none`, `bearer_token`, `basic_auth` | `logs:read` | **PASS** (MockTransport) | **NOT RUN** (no live service) |
| **GitHub** | **Implemented (MVP)** | `connection_test`, `git_commits`, `deployments_read`, `resource_metadata` | `none`, `bearer_token` | `git:read`, `deployments:read` | **PASS** (MockTransport) | **NOT RUN** (requires approval) |
| **Grafana** | **Deferred** | — | — | — | — | Not registered |
| **Kubernetes** | **Deferred** | — | — | — | — | Not registered |
| **Google Cloud / AWS** | **Deferred** | — | — | — | — | Not registered |
| **OTLP Ingestion** | **Deferred (Phase 6)** | AI-side parser exists | — | — | — | Not registered |
| **Webhooks** | **Deferred (Phase 6)** | — | — | — | — | Not registered |

---

## 3. Credential Encryption & Rotation

- **Algorithm:** `AES-256-GCM` (`cryptography`), random 96-bit nonce per encryption.
- **Tenant Binding (AAD):** Associated Authenticated Data binds `workspace_id`, `integration_id`, and `key_version` (SHA-256 `aad_hash` also stored), blocking cross-tenant ciphertext substitution.
- **Key Injection:** `CREDENTIAL_ENCRYPTION_KEY` (32-byte URL-safe base64) injected externally in production.
- **Three distinct operations:**
  1. **Replacing stored credential** (`POST /api/v1/integrations/{id}/rotate-credentials`): Encrypts new secret locally & resets `health_status` to `unknown`.
  2. **Rotating app encryption key:** Add new `key_version` to cipher keyring, encrypt new writes with active version, keep older version read-only until re-encrypted.
  3. **Revoking upstream credential:** Must be performed separately at the external provider (Core does **not** auto-revoke upstream tokens).

---

## 4. Network Security & SSRF Policy (`src/ev_masre_core/integrations/network.py`)

- Allows only `https://` by default (`http://` allowed only when `CONNECTOR_ALLOW_HTTP_DEV=true`, forbidden in `production`).
- Rejects embedded `user:pass@` URL userinfo.
- Blocks cloud metadata IPs (`169.254.169.254`, `169.254.170.2`), link-local, multicast, and unspecified addresses unconditionally.
- Blocks loopback/RFC1918/reserved IPs unless hostname is explicitly allowlisted via `CONNECTOR_ALLOWED_PRIVATE_HOSTS`.
- HTTP client disables redirects (`follow_redirects=False`), enforces TLS verification (`verify=True`), enforces response byte caps (`CONNECTOR_MAX_RESPONSE_BYTES`), concurrency semaphores, and bounded exponential backoff with jitter + `Retry-After`.

