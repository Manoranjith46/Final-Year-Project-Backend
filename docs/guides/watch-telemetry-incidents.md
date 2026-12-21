# EV-MASRE Core Backend — Watch, Telemetry & Incidents Guide (Phase 6)

---

## 1. Watch Manager & Single-Iteration Runner

- **Endpoints:** `POST /api/v1/watches`, `GET /api/v1/watches`, `GET /api/v1/watches/{id}`, `PATCH /api/v1/watches/{id}`, `POST /api/v1/watches/{id}/start`, `POST /api/v1/watches/{id}/stop`, `GET /api/v1/watches/{id}/status`, `GET /api/v1/watches/{id}/events`.
- **Lifecycle honesty:** Phase 6 persists requested `status` (`paused`, `active`, `stopped`) and reports `worker_execution_state: "not_started_phase6"`. **No background polling loops run in Phase 6** (reserved for Phase 7 workers).
- **Single-iteration execution (`MonitoringRunner.run_once`):**
  1. Verifies watch not stopped and integration still enabled & in scope.
  2. Executes collector **outside** long DB transactions.
  3. Revalidates watch state before advancing checkpoint or persisting events.
  4. Never advances `last_success_at` on failed collections.

---

## 2. Telemetry Retrieval & Operational Event Ingestion

- **Read endpoints:** `GET /api/v1/telemetry/metrics`, `GET /api/v1/telemetry/logs`, `GET /api/v1/telemetry/alerts`, `GET /api/v1/telemetry/services/{service_id}/health`.
- **Availability semantics:** Explicitly returns `available`, `empty`, `stale`, `partial`, `provider_unavailable`, `permission_failure`, or `unsupported_capability` — never fabricates healthy zero-valued data.
- **Gap noted:** Live Prometheus `/api/v1/alerts` polling is not yet implemented; `GET /api/v1/telemetry/alerts` returns `unsupported_capability` honestly and directs producers to `POST /api/v1/telemetry/events`.
- **Signed event intake (`POST /api/v1/telemetry/events` -> `202 Accepted`):**
  - Verifies `X-EV-Signature` (`sha256=<hmac>`) over `<X-EV-Timestamp>.<raw_body>` with constant-time `hmac.compare_digest`.
  - Rejects timestamps outside `±300s` replay window.
  - Deduplicates deliveries durably via `idempotency_keys` (`webhook:{integration_id}:{delivery_id}`).

---

## 3. Deterministic Detection, Deduplication & Incident Lifecycle

- **DetectionEngine:** Supports `metric_threshold`, `log_pattern`, and `service_unavailable` rules (zero ML/LLM calls; `insufficient_data` never treated as `normal`).
- **Deduplication (`compute_dedup_key`):** Scoped SHA-256 of `(workspace_id, project_id, service_name, source_integration_id, fingerprint)`. Repeated alerts correlate onto the existing active incident timeline.
- **State Machine:** `PATCH /api/v1/incidents/{id}` updates metadata only. Protected transitions use `POST /acknowledge` (`open -> monitoring`), `POST /close` (`-> resolved`, `recovery_verified=False`), and `POST /reopen` (`resolved -> open`).
- **Evidence & Outbox Handoff:** `EvidenceService` creates redacted, provenance-backed `evidence_records`, checksummed `evidence_bundles`, and `evidence_bundle_items`. Incident creation atomically persists a `pending` `outbox_events` row for `stream:investigations` (NOT published in Phase 6).

