# EV-MASRE Backend — AI–Core Integration Contract

> **Phase / Task:** Backend Development Phase 1 — Task 4  
> **Source of Truth (Verified):** `AI/src/ev_masre_ai/orchestration/core_adapter.py`, `AI/src/ev_masre_ai/schemas/evidence.py`, `AI/src/ev_masre_ai/schemas/findings.py`, `AI/docs/architecture/ai-core-contract-guide.md`.  
> **Status:** Python contracts **Verified (implemented offline)**. HTTP `/internal/v1` transport wrapper **Planned (not yet implemented)**.  
> **Date:** 2026-12-20

---

## 1. Existing Python Contract vs. Planned HTTP Transport

| Aspect | Current Reality (Verified in `AI/`) | Target Architecture (Hard Constraints #3, #5, #6) |
| :--- | :--- | :--- |
| **Invocation Boundary** | In-process Python protocol `CoreInvestigationGateway.investigate(CoreIncidentPayload) -> CoreInvestigationResponse` via `CoreWorkflowAdapter` | Private authenticated HTTP/JSON API `/internal/v1/investigations` hosted by an independent AI service |
| **Imports** | Callers in Python import `ev_masre_ai` directly | Backend `ev_masre_core` **must NOT import `ev_masre_ai`**. Backend maintains mirrored Pydantic DTOs inside `ai_gateway/` validated by contract tests. |
| **Transport Security** | In-process memory | Private Docker/service network + service-to-service auth token (mTLS in prod) + `X-Correlation-ID` + strict timeouts |

---

## 2. Verified Request Contract — `CoreIncidentPayload`

Both request and response schemas enforce `extra="forbid"` and `str_strip_whitespace=True`.

| Field | Type | Required | Default / Validation | Notes |
| :--- | :--- | :---: | :--- | :--- |
| `incident_id` | `str` | Yes | `min_length=1` | Core incident identifier |
| `trace_id` | `str \| None` | No | `None` (auto `uuid4().hex`) | Backend passes `correlation_id` here for end-to-end tracing |
| `service_names` | `list[str]` | Yes | `min_length=1` | Affected services in scope |
| `incident_window` | `TimeWindow` | Yes | `start`, `end` (`end > start`, matching tz awareness) | Use UTC timezone-aware timestamps |
| `baseline_window` | `TimeWindow` | Yes | `start`, `end` (`end > start`, matching tz awareness) | Healthy comparison interval |
| `symptom_summary` | `str` | Yes | `min_length=1` | Human or alert-manager summary |
| `telemetry_input` | `TelemetryAgentInput` | No | Empty default | Inline `TelemetrySnapshot` or query overrides |
| `code_change_input` | `CodeChangeAgentInput` | No | Empty default | Inline `ChangeSnapshot` or path hints |
| `knowledge_input` | `KnowledgeAgentInput \| None` | No | `None` | Optional query override, `service_filter`, `top_k` |
| `investigation_timeout_seconds` | `float` | No | `45.0` (`0 < x <= 3600`) | End-to-end deadline |
| `max_refinement_retries` | `int` | No | `1` (`0` or `1`) | Bounded retry after `REJECTED` verdict |
| `enable_verification_llm` | `bool` | No | `True` | Toggle Verification Pass 2 LLM critique |
| `metadata` | `dict[str, Any]` | No | `{}` | Non-secret Core routing metadata (e.g., `workspace_id`, `project_id`) |

---

## 3. Verified Response Contract — `CoreInvestigationResponse`

| Field | Type | Safety / Semantics |
| :--- | :--- | :--- |
| `incident_id` | `str` | Echoed from request |
| `trace_id` | `str` | Echoed or auto-generated |
| `investigation_status` | `"completed" \| "partial" \| "inconclusive" \| "failed"` | Pipeline completeness |
| `verification_verdict` | `VerificationVerdict` | `"verified" \| "partially_verified" \| "rejected" \| "inconclusive"` |
| `calibrated_confidence` | `ConfidenceAssessment` | `score` in `[0.0, 1.0]`, `level` (`high \| medium \| low \| unknown`), `uncertainty_factors`, `assumptions` |
| `summary` | `str` | Secret-scrubbed summary |
| `hypotheses` | `list[DiagnosisHypothesis]` | `rank`, `title`, `root_cause_summary`, `supporting_evidence_ids` (non-empty), `contradicting_evidence_ids`, `confidence`, `distinction_notes` |
| `recommended_actions` | `list[RecommendedAction]` | Cleared to `[]` unless `safety_compliant=True`; every item enforces `requires_human_approval: Literal[True] = True` |
| `evidence_catalog` | `dict[str, EvidenceRecord]` | Keyed by `evidence_id`; contains `source_agent`, `category`, `title`, `summary`, `facts`, `provenance`, `confidence` |
| `stage_statuses` | `dict[str, AgentStatus]` | Per-agent status (`success \| partial \| no_data \| timed_out \| failed \| skipped`) |
| `refinement_attempts` | `int` | `0` or `1` |
| `approval_required` | `Literal[True]` | **Invariant — always `True`** |
| `remediation_executed` | `Literal[False]` | **Invariant — always `False`** |
| `warnings` | `list[str]` | Deduplicated, secret-scrubbed |
| `errors` | `list[AgentError]` | `code`, `message` (scrubbed), `agent_name`, `retryable`, `details` |
| `trace_summary` | `list[ExecutionSpanRecord]` | Per-stage timing/status spans |
| `total_duration_ms` | `float` | Wall-clock elapsed time (`>= 0.0`) |
| `total_usage` | `TokenUsage \| None` | Sum of agent token counts (note: includes `LocalHashEmbeddingProvider` local regex tokens if active) |

---

## 4. Non-Negotiable Safety Invariants

Backend `ai_gateway/` must **reject** (fail closed) any response violating these invariants:

1. `approval_required: Literal[True]` — must always be `True`.
2. `remediation_executed: Literal[False]` — must always be `False`.
3. `RecommendedAction.requires_human_approval: Literal[True]` — every recommended action must require human approval.
4. `evidence_id` citation integrity — backend persists only evidence records present in `evidence_catalog` and flags any dangling citations before creating approval requests.
5. `action_type` allowlist — backend treats `RecommendedAction.action_type` as untrusted advisory text until mapped to a strictly allowlisted connector operation.

---

## 5. Error & Failure Semantics

| `investigation_status` | Typical `verification_verdict` | Backend Worker Action |
| :--- | :--- | :--- |
| `completed` | `verified` (or `rejected` with healthy stages) | Persist evidence, diagnosis, verdict. Queue approval request **only** if `verified` and `recommended_actions` is non-empty and allowlisted. |
| `partial` | `partially_verified` | Persist with `uncertainty_factors` highlighted; require elevated human review before approval. |
| `inconclusive` | `inconclusive` | Valid early exit when zero evidence collected (`errors=[]`). Route incident to manual SRE triage; do not retry blindly. |
| `failed` | `inconclusive` | Inspect `errors[].retryable`. Retry with bounded exponential backoff only if retryable; otherwise mark investigation failed and surface alert. |

### HTTP Wrapper Error Semantics (Planned `/internal/v1`)

| HTTP Status | Meaning | Backend Retry Policy |
| :--- | :--- | :--- |
| `400` / `422` | Invalid `CoreIncidentPayload` | Do **not** retry (bug/contract mismatch) |
| `401` / `403` | Invalid service auth token | Do **not** retry; alert ops |
| `408` / `429` / `502` / `503` / `504` | Transient AI/provider outage | Retry with bounded backoff + `Retry-After` respect |
| `500` | Unhandled AI service error | Limited retry if idempotent; otherwise DLQ & alert |

---

## 6. Recommended Future Contract Enhancements (Requires AI + Core Approval)

1. Split `total_usage` into `external_llm_usage` and `local_embedding_usage` (non-breaking optional fields).
2. Add explicit `schema_version` field (e.g., `"1.0"`) on the HTTP envelope for safer rolling upgrades.
3. Add workspace/tenant isolation assertion field (`tenant_id` in `metadata` vs. top-level) for AI-owned Qdrant queries.

