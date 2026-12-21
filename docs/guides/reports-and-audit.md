# Reports & Audit Guide (Phase 11)

## Report Architecture

- **Async generation:** `POST /api/v1/reports` returns `202 Accepted` and atomically creates a `reports` row (`queued`), a `job_records` row (`report.generate`), an `outbox_events` row (`pending`), and an `audit_events` row (`report.requested`).
- **Deterministic assembly:** `assemble_report_document()` reads persisted incident, timeline, evidence, investigation, hypotheses, verification, policy, approval, remediation, recovery, and audit records without calling any LLM. Secret patterns are redacted before rendering.
- **Supported formats:** `pdf` (minimal standards-compliant PDF 1.4, zero extra dependencies), `json`, and `markdown`.
- **Sandboxed artifact storage:** `LocalArtifactStore` enforces `Path.resolve().is_relative_to(root)`, atomic write-then-rename (`os.replace`), 10 MiB size cap, and SHA-256 verification on read. Internal `storage_uri` paths are never returned in API responses.
- **Retention safety:** `DELETE /api/v1/reports/{report_id}` (`204 No Content`) deletes only the report record and artifact — source incidents, investigations, approvals, remediations, and audit history are preserved.

## API Surface

### Reports (`/api/v1/reports`)
- `POST /api/v1/reports` (`202`, `report:create`) — fields: `incident_id`, `format`, `include_evidence`, `include_audit`
- `GET /api/v1/reports` (`200`, `report:read`) — pagination defaults `page=1`, `limit=20`, max `100`
- `GET /api/v1/reports/{report_id}` (`200`, `report:read`)
- `GET /api/v1/reports/{report_id}/download` (`200`, `report:read`) — safe `Content-Disposition` filename & verified SHA-256
- `DELETE /api/v1/reports/{report_id}` (`204`, `report:create`)

### Audit (`/api/v1/audit` — strictly read-only)
- `GET /api/v1/audit/events` (`200`, `audit:read`) — filters: `actor_id`, `action`, `outcome`, `resource_type`, `since`, `until`, `page`, `limit`
- `GET /api/v1/audit/events/{event_id}` (`200`, `audit:read`)
- `GET /api/v1/audit/incidents/{incident_id}` (`200`, `audit:read`)

