# EV-MASRE Backend — Threat Model (STRIDE Summary)

> **Phase / Task:** Backend Development Phase 1 — Task 7  
> **Status:** Proposed Baseline  
> **Date:** 2026-12-20

| ID | Threat (STRIDE) | Affected Component | Severity | Primary Mitigations |
| :--- | :--- | :--- | :---: | :--- |
| **T-01** | **Spoofing:** Forged JWT or stolen refresh token | `auth/`, `/api/v1` | High | Asymmetric short-lived JWT (`15m`), rotating SHA-256-hashed refresh tokens with family reuse detection, Argon2id |
| **T-02** | **Spoofing:** Forged inbound alert webhook / replay | `/api/v1/webhooks` | High | HMAC-SHA256 (`compare_digest`), `±5m` timestamp window, delivery ID deduplication, rate limits |
| **T-03** | **Tampering:** Approval parameter swap (TOCTOU) | `policy/`, `remediation/` | Critical | SHA-256 `action_params_hash` bound into `approval_requests` and `approval_decisions`; verified again immediately before execution |
| **T-04** | **Tampering / Elevation:** Prompt injection causes unsafe remediation | AI Service → Backend | Critical | AI invariants (`approval_required=True`, `remediation_executed=False`), deterministic backend allowlist, zero shell execution, mandatory human approval |
| **T-05** | **Elevation of Privilege:** Cross-tenant workspace/project access (IDOR) | All `/api/v1/workspaces/*` | High | Mandatory `workspace_id` membership check on every query, composite FKs, `404` masking across tenants |
| **T-06** | **Information Disclosure:** Secret leak via logs, errors, or API responses | `observability/`, `integrations/` | High | AES-256-GCM encrypted credentials at rest, never returned in APIs, recursive redaction + `scrub_secrets()` |
| **T-07** | **Information Disclosure / SSRF:** Malicious connector URL targets internal metadata (`169.254.169.254`) or loopback | `integrations/` | High | Scheme/host allowlist, DNS IP blocklist, `follow_redirects=False`, no URL userinfo |
| **T-08** | **Repudiation:** Unattributed approval or remediation | `audit_events` | High | Append-only immutable `audit_events` with `actor_id`, `correlation_id`, `action`, `outcome`, UTC timestamp |
| **T-09** | **Denial of Service:** Alert storm floods AI/LLM budget & worker queue | `/webhooks`, `workers/` | Medium | Incident deduplication (`dedup_key`), rate limiting, bounded worker concurrency, per-investigation timeout, DLQ |
| **T-10** | **Tampering / Duplicate Execution:** Race condition runs remediation twice | `workers/`, `remediation/` | Critical | Unique `idempotency_key` on `remediation_actions`, `SELECT ... FOR UPDATE` state claim (`WHERE status='approved'`), durable checkpoints |
| **T-11** | **Information Disclosure:** Unauthorized direct access to AI `/internal/v1` | AI Service | High | Private network isolation (no public ingress), service-to-service auth token (mTLS in prod) |
| **T-12** | **False Resolution:** Incident closed before recovery confirmed | `remediation/` | Medium | Recovery verification check required (`recovery_checks.status == 'passed'`) before automatic transition to `resolved` |

