# EV-MASRE Backend — Project Baseline & Architecture Review

> **Phase / Task:** Backend Development Phase 1 — Task 1  
> **Status:** Complete (Read-Only Audit of Accessible Workspaces)  
> **Date:** 2026-12-20  
> **University-Approved Project Title:** Enhancing Operational Productivity and Accuracy in Enterprise Workflows Through Collaborative Multi-Agent AI System Deployment.  
> **Original Approved PICO:** **P:** Low efficiency, high error rate and slow workflows · **I:** Multi-agent AI architecture and RAG-based knowledge access · **C:** Single-Agent AI System · **O:** High accuracy, low latency and automated reporting.

---

## 1. Review Scope & Material Availability

This review inspects the actual contents of accessible local workspaces without modifying the AI repository or assuming the presence of unavailable files. Real secret files (e.g., `AI/.env`) were **not** read.

| Reference Material | Expected / Referenced In | Accessibility Status | Notes |
| :--- | :--- | :--- | :--- |
| Backend workspace (`d:/Projects/Project/Backend/`) | Current workspace | **Accessible (empty)** | Contains only `.git/` (branch `main`, no commits yet). No backend source code, `pyproject.toml`, `README.md`, `Logs.md`, or tests exist yet. |
| AI repository (`d:/Projects/Project/AI/`) | Read-only reference | **Accessible** | Full repo inspected: `src/ev_masre_ai/`, `docs/adr/0001–0005`, `docs/architecture/`, `docs/evaluation/`, `compose.yaml`, `pyproject.toml`, `.python-version`, `README.md`. (`AI/.env` intentionally skipped.) |
| `DD-HLD.pdf` / `DD-HLD.docx` | `d:/Projects/Architecture/Phase - 1/` | **Accessible** | All 11 pages of `DD-HLD.pdf` reviewed (text layer). High-level conceptual overview predating verified AI implementation. |
| `DD-LLD.docx` | `d:/Projects/Architecture/Phase - 1/` | **Present (not parsed in this pass)** | File exists on disk alongside `DD-HLD.pdf`. Needs targeted review if low-level diagram/table details are required in Phase 2. |
| `Final.pdf` / `Final.docx`, `Project - 1..3.docx` | `d:/Projects/Architecture/` | **Present (not parsed)** | University thesis/proposal documents; not relied upon for wire-level backend contracts. |
| `EV.docx` | Task prompt | **Unavailable** | Not found in `d:/Projects/Project/` or `d:/Projects/Architecture/`. |
| `EV-MASRE_API_Architecture_Specification_v1.docx` | Task prompt | **Unavailable** | Not found in accessible workspaces. **Impact:** Exact public REST endpoint paths, query parameters, pagination shapes, and WebSocket event schemas cannot be finalized until this file is supplied. |
| `EV-MASRE_Detailed_Project_Handover.md` | Task prompt | **Unavailable** | Not found in accessible workspaces. |
| `EV-MASRE_Brief_Project_Summary.md` | Task prompt | **Unavailable** | Not found in accessible workspaces. |
| Frontend repository (Next.js App Router) | Task prompt | **Unavailable** | No `Frontend` directory exists under `d:/Projects/Project/`. **Impact:** Frontend API client expectations, token-storage mechanism, and exact JSON field casings cannot be verified directly. |

> [!WARNING]
> Because `EV-MASRE_API_Architecture_Specification_v1.docx` and the Frontend repository are not accessible in this environment, no endpoint paths or frontend field contracts are fabricated as "verified." All API contracts beyond the inspected AI Python schemas are explicitly marked **Proposed / Provisional** pending access to those sources.

---

## 2. Component Status Classification

Distinction between **Implemented**, **Verified**, **Planned**, and **Unavailable** components across the EV-MASRE system:

| Component | Status | Evidence / Location |
| :--- | :--- | :--- |
| **Backend repository git init** | Implemented (empty) | `d:/Projects/Project/Backend/.git` (`main`, 0 commits) |
| **FastAPI backend API service** | Planned | Not yet implemented; target layout proposed in [repository-structure.md](repository-structure.md) |
| **Backend background worker process** | Planned | Not yet implemented; target design in [durable-workflow-design.md](durable-workflow-design.md) |
| **PostgreSQL 17 container config** | Implemented (infra) | `AI/compose.yaml` (`postgres:17`, port `127.0.0.1:5432`, volume `postgres_data`) |
| **PostgreSQL relational schema & Alembic migrations** | Planned | Proposed in [database-design.md](../database/database-design.md); no tables or migrations created |
| **Redis 7 container config** | Implemented (infra) | `AI/compose.yaml` (`redis:7-alpine`, `--appendonly yes`, port `127.0.0.1:6379`, volume `redis_data`) |
| **Redis Streams job transport & consumer groups** | Planned | Not yet implemented; designed in [durable-workflow-design.md](durable-workflow-design.md) |
| **Qdrant container config** | Implemented (infra) | `AI/compose.yaml` (pinned digest, Qdrant 1.20.4, port `127.0.0.1:6333`, volume `qdrant_data`) |
| **AI 5-agent workflow (`ev_masre_ai`)** | Implemented & offline-verified | `AI/src/ev_masre_ai/` (`TelemetryAgent`, `CodeChangeAgent`, `KnowledgeAgent`, `DiagnosisAgent`, `VerificationAgent`) |
| **AI multi-provider LLM gateway** | Implemented; Groq previously live-verified | `AI/src/ev_masre_ai/providers/llm_gateway.py` (`openai`, `gemini`, `anthropic`, `groq`); OpenAI live test previously recorded `FAIL` (HTTP 400) |
| **AI embedding gateway & RAG stores** | Implemented & offline-verified | `embedding_gateway.py` (`local_hash`, `openai`, `gemini`); `InMemoryVectorStore`, `SqliteVectorStore` (local file verified), `QdrantVectorStore` (REST mocked) |
| **AI–Core Python contracts** | Implemented & offline-verified | `CoreIncidentPayload`, `CoreInvestigationResponse`, `CoreWorkflowAdapter`, `CoreInvestigationGateway` in `core_adapter.py` |
| **Private AI HTTP service (`/internal/v1`)** | Planned | **Not implemented** in `AI/`. `ev_masre_ai` is currently an importable Python package, not an HTTP server. |
| **Live external connectors (Prometheus, Loki, GitHub)** | Implemented (read-only adapters); live validation pending | `AI/src/ev_masre_ai/agents/{telemetry,code_change}/`; mocked offline tests complete |
| **Next.js App Router frontend** | Unavailable for inspection | Reported as complete with mock data in project baseline; repository not present locally |
| **Core ML models (ML-01A, ML-01B, ML-02)** | Separate parallel workstream | Out of scope for Backend Phase 1 (Isolation Forest, TF-IDF + LogReg, Random Forest) |

---

## 3. Existing Repository Conventions (from AI Reference Repo)

The AI repository establishes clean Python engineering conventions that the Backend should preserve for consistency:

- **Python version:** `3.12` (`.python-version` = `3.12`, `requires-python = ">=3.12,<3.14"`).
- **Package manager & build:** `uv` (`uv.lock`) with `hatchling>=1.25` and `src/` layout (`src/ev_masre_ai/` → mirror as `src/ev_masre_core/`).
- **Validation & settings:** `pydantic>=2.9,<3.0` and `pydantic-settings>=2.6,<3.0` with `extra="forbid"`, `str_strip_whitespace=True`, and `SecretStr` for credentials.
- **HTTP client:** `httpx>=0.28,<1.0` with pooling, timeouts, `follow_redirects=False`, and bounded retries.
- **Quality toolchain:** `pytest>=8.3`, `pytest-asyncio>=0.24` (`asyncio_mode = "auto"`), `pytest-cov>=6.0`, `ruff>=0.8` (`line-length = 100`, Google docstrings `D`, security `S`), `mypy>=1.13` (`strict = true`, `pydantic.mypy`).
- **Documentation & logging:** `docs/adr/`, `docs/architecture/`, `docs/evaluation/`, `docs/standards/`, and chronological `Logs.md` (kept separate from structured JSON runtime logs).
- **Existing Docker Compose (`AI/compose.yaml`):** Local development stack named `ev-masre-dev`, binding all ports strictly to `127.0.0.1` (`6333`, `5432`, `6379`) with named volumes and `POSTGRES_PASSWORD` required via `.env`.

---

## 4. AI–Core Integration Boundaries (Observed)

From `AI/src/ev_masre_ai/orchestration/core_adapter.py` and `AI/docs/architecture/ai-core-contract-guide.md`:

- **Entry point:** `CoreWorkflowAdapter.from_settings(settings, ...)` implementing `CoreInvestigationGateway.investigate(payload: CoreIncidentPayload) -> CoreInvestigationResponse`.
- **Execution model:** Stage 1 (`telemetry`, `code_change`, `knowledge`) runs concurrently (`required=False`), Stage 2 (`diagnosis`) synthesizes hypotheses, Stage 3 (`verification`) runs Pass 1 deterministic audit + optional Pass 2 LLM critique, with at most 1 bounded refinement retry (`max_refinement_retries` ∈ `{0, 1}`).
- **Default wiring caveat:** `from_settings()` leaves `telemetry_source=None`, `vcs_source=None`, `vector_store=InMemoryVectorStore()` (empty), and defaults embeddings to `LocalHashEmbeddingProvider` unless explicitly injected.
- **Non-negotiable AI safety invariants:**
  - `CoreInvestigationResponse.approval_required: Literal[True] = True`
  - `CoreInvestigationResponse.remediation_executed: Literal[False] = False`
  - `RecommendedAction.requires_human_approval: Literal[True] = True`
  - `recommended_actions` is cleared to `[]` unless `VerificationReport.safety_compliant is True`.
- **Secret handling:** `scrub_secrets()` strips `gsk_`, `sk-`, `AIza`, bearer tokens, and key-value credentials from summaries, warnings, and `AgentError.message`.

---

## 5. Conflicts Between Older Documents and Verified Baseline

| # | Topic | Older `DD-HLD.pdf` Proposal | Verified Implementation / Hard Constraint | Resolution Status |
| :---: | :--- | :--- | :--- | :--- |
| 1 | **AI Orchestration Framework** | Mentions LangGraph or similar framework | Custom `WorkflowRunner` + `IncidentOrchestrator` in `ev_masre_ai` (no LangGraph dependency) | **Resolved in favor of verified implementation.** Do not introduce LangGraph. |
| 2 | **Vector Database** | Mentions PostgreSQL + `pgvector` | **Qdrant** (AI-owned, pinned in `compose.yaml`, `QdrantVectorStore`) + `SqliteVectorStore` / `InMemoryVectorStore` (ADR-0005) | **Resolved in favor of verified implementation.** Qdrant remains AI-owned; no `pgvector` embeddings in PostgreSQL. |
| 3 | **Execution & Recovery "Agents"** | Lists "Execution Agent" and "Recovery Agent" alongside the 5 AI agents | Hard constraint: AI cannot authorize or execute remediation. Policy evaluation, remediation execution, and recovery verification are **deterministic backend services**. | **Resolved in favor of hard constraint.** Keep strictly 5 AI agents (advisory-only). |
| 4 | **Deployment Target** | Lists Docker / Kubernetes / Kind | Hard constraint: Do not introduce Kubernetes infrastructure without explicit approval. Local `compose.yaml` exists. | **Resolved in favor of Docker Compose.** Kubernetes deferred / out of scope. |
| 5 | **AI Service Transport** | `core_adapter.py` is currently an **in-process Python adapter** | Hard constraint #3 & #5: Separate, independently deployable AI service accessed via private authenticated `/internal/v1` API (no direct backend imports of AI agents). | **Unresolved implementation gap (requires thin HTTP wrapper in AI repo later).** Documented in [ai-core-integration-contract.md](../api/ai-core-integration-contract.md). |
| 6 | **`.env` File Naming Convention** | `AI/README.md` mixes references to `.env` (`ENVIRONMENT=dev\|staging\|prod`) and legacy `.env.<APP_ENV>` (`APP_ENV=development\|staging\|production`) | `load_settings()` supports `ENVIRONMENT` (and legacy `APP_ENV`, rejecting conflicts) and never loads `.env` in `prod` | **Requires cleanup alignment** before deploying both services together. |
| 7 | **`total_usage` Token Accounting** | `CoreInvestigationResponse.total_usage` combines LLM tokens and `LocalHashEmbeddingProvider` regex token counts | Documented in AI contract guide as a known future change requiring AI + Core agreement | **Open decision** (propose splitting `external_llm_usage` vs. `local_embedding_usage` in a future contract version). |
| 8 | **Shared `compose.yaml` Location** | `compose.yaml` currently lives inside `AI/` | Defines shared `postgres:17`, `redis:7-alpine`, and `qdrant` for the whole project | **Open decision** whether to keep `AI/compose.yaml` authoritative or promote to a root-level compose file with backend services added. |

---

## 6. Unresolved Decisions Requiring User Approval

1. **Supply missing reference documents:** Provide `EV-MASRE_API_Architecture_Specification_v1.docx`, `EV.docx`, and read-only access to the Frontend repository so endpoint inventories and UI payloads can be finalized against actual specs.
2. **AI service HTTP wrapper ownership:** Confirm whether a dedicated FastAPI `/internal/v1` wrapper will be added to the AI repository (keeping `ev_masre_ai` untouched internally) to satisfy hard constraint #5 without direct imports.
3. **Compose topology:** Decide whether backend API and worker containers join `AI/compose.yaml` or a new shared root `compose.yaml`.
4. **Telemetry/VCS adapter ownership:** Confirm whether Backend workers push inline snapshots (`TelemetrySnapshot`, `ChangeSnapshot`) to `/internal/v1` or the AI service pulls directly from Prometheus/Loki/GitHub using configured credentials.
5. **Token usage contract evolution:** Approve whether to keep `total_usage` as-is for v1 or coordinate a non-breaking addition of `external_llm_usage` and `local_embedding_usage`.

