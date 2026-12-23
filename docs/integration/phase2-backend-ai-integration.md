# Phase 2 — Backend–AI Contract Alignment & Integration

> **University-Approved Project Title:** Enhancing Operational Productivity and Accuracy in Enterprise Workflows Through Collaborative Multi-Agent AI System Deployment.  
> **Original Approved PICO:** **P:** Low efficiency, high error rate and slow workflows · **I:** Multi-agent AI architecture and RAG-based knowledge access · **C:** Single-Agent AI System · **O:** High accuracy, low latency and automated reporting.

This document records the Phase 2 contract audit, cross-repository alignment, and verified real TCP HTTP communication between `ev-masre-core` (Backend) and `ev-masre-ai` (AI).

---

## 1. Contract Audit & Root Causes Resolved (7 Total)

All 7 mismatches were resolved on the Backend side under contract version **`1.0`**, with **zero weakening of AI's `extra="forbid"` schemas** and **zero cross-repository imports in production code**:

| # | Field / Layer | Root Cause | Resolution |
| :--- | :--- | :--- | :--- |
| 1 | `mapper.py` `core_evidence` | Sent undeclared `core_evidence` key inside strict `TelemetryAgentInput` / `CodeChangeAgentInput` (HTTP `422`). | Maps real fields into `snapshot.metrics` / `snapshot.logs` / `snapshot.changes` without fabricating values; preserves full `core_evidence_refs` in `metadata`. |
| 2 | `metadata` value types | `AgentExecutionContext.metadata` requires `dict[str, str]`; Backend sent `int` (`core_evidence_count`) and `list` (`core_evidence_refs`), causing HTTP `500`. | Serialized as `str` and compact JSON string in `mapper.py`. |
| 3 | `DiagnosisHypothesis.confidence` | AI emits nested `ConfidenceAssessment` dict; Backend expected flat `float` + `confidence_level`. | Normalized nested dict (and kept legacy float support) in Backend `contracts.py`. |
| 4 | `EvidenceRecord.facts` | AI emits `dict[str, Any]`; Backend expected `list[str]`. | Widened Backend `facts` to `dict[str, Any] | list[str]`. |
| 5 | `EvidenceRecord.confidence` | AI emits nested `ConfidenceAssessment` dict; Backend expected `float | None`. | Normalized nested dict to score float in Backend `contracts.py`. |
| 6 | `TokenUsage` & `ConfidenceAssessment.level` | AI allows `None` token counts and nullable `level`. | Aligned nullability and automatic derivation in Backend `contracts.py`. |
| 7 | Client/server timeout alignment | Both defaulted to `45.0s`, risking ambiguous client timeouts. | Bumped Backend default `ai_service_timeout_seconds` to `60.0s` (15s margin). |

---

## 2. Two-Process Cross-Repository TCP HTTP Verification

Verified between separate virtual environments (`AI/.venv` running FastAPI/Uvicorn on `127.0.0.1:18101` with deterministic offline LLM, and `Backend/.venv` running `build_core_incident_payload` → `HttpAIGateway` → `validate_investigation_response`):

- `GET /internal/v1/health` → `{"status": "ok"}`
- `GET /internal/v1/readiness` → `{"status": "ready"}`
- Authorized `POST /internal/v1/investigations` → `CROSS_REPO_AUTHORIZED_OK` (`status=completed`, `hyp_conf=0.85`, `approval_required=True`, `remediation_executed=False`, `tokens=59`, `evidence_keys=['chg-001']`, `validate_investigation_response().valid == True`)
- Unauthorized `POST /internal/v1/investigations` (wrong token) → `CROSS_REPO_UNAUTH_OK` (`code=ai_auth_failed`)

---

## 3. Regression Results

- **AI (`AI/`)**: `ruff check .` ✅, `ruff format --check .` ✅ (147 files), `mypy src` ✅ (73 files), `pytest --cov=ev_masre_ai` → **`371 passed, 4 deselected, 0 failed, 91% coverage`** (no AI production code changed in Phase 2).
- **Backend (`Backend/`)**: `ruff check .` ✅, `mypy src` ✅ (136 files), `pytest --cov=ev_masre_core` → **`101 passed, 5 deselected, 0 failed, 90.24% coverage`** (`mapper.py`: `100%`).

---

## 4. Known Limitations & Phase 3 Prerequisites

- **Process-local idempotency**: AI service idempotency store is in-memory only (not restart-safe or distributed across replicas).
- **Container orchestration deferred to Phase 3**: `AI/Dockerfile`, `AI/compose.yaml`, and root `Makefile` updates to launch `ev_masre_ai.server_main` inside Docker and wire `AI_SERVICE_TOKEN` across containers belong to Phase 3.
- **No live LLM or Frontend integration**: Deferred to subsequent phases.

