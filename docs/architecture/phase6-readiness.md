# EV-MASRE Backend — Phase 6 Readiness Assessment

> **Phase:** Transition from Phase 5 (External Integrations) → Phase 6 (Watch, Telemetry & Incidents)  
> **Status:** **READY FOR PHASE 6** (Pending Owner Review & Live Docker Verification)  
> **Date:** 2026-12-20

---

## 1. Readiness Verdict

External integration management, AES-256-GCM credential encryption, SSRF-safe async HTTP resilience, provider registry, and read-only Prometheus/Loki/GitHub connectors are complete and offline-verified (**90.49%** coverage, 53 passed, strict Mypy clean, Ruff clean).

---

## 2. Proposed Phase 6 Task List (Do Not Execute Yet)

1. Implement watch session CRUD endpoints (`/api/v1/workspaces/{ws_id}/projects/{proj_id}/watches`).
2. Implement read-only telemetry proxy endpoints (`/telemetry/metrics`, `/telemetry/logs`) reusing Phase 5 connectors with strict permission & resource-scope checks.
3. Implement signed inbound alert webhook intake (`POST /api/v1/webhooks/{integration_id}`) with HMAC-SHA256 verification and replay protection.
4. Implement incident ingestion, deduplication (`dedup_key`), idempotency (`Idempotency-Key`), and transactional outbox creation (`202 Accepted`).
5. Implement incident listing, detail, timeline events, evidence listing, and controlled manual resolution endpoints.
6. Add comprehensive offline unit/security tests, update documentation, `README.md`, and `Logs.md`.

