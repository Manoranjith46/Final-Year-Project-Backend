# AI–Core Integration Guide (Phase 8)

## Architecture Boundary

EV-MASRE Core integrates with the independent AI subsystem strictly over a private, authenticated HTTP boundary (`/internal/v1`).

- **No direct imports** of `ev_masre_ai` modules inside `src/ev_masre_core/`.
- **Core owns:** incident lifecycle, evidence authorization, credential redaction, durable jobs, investigation persistence, agent execution history, policy enforcement, human approval, and remediation.
- **AI owns:** five-agent workflow (`telemetry`, `code_change`, `knowledge`, `diagnosis`, `verification`), LLM gateway, RAG/Qdrant vector store, and evidence-grounded synthesis.

## Proposed Thin AI HTTP Wrapper (Awaiting Owner Approval)

Inspection of `d:\Projects\Project\AI` confirmed that **no HTTP server currently exists in the AI repository**; only the in-process Python `CoreWorkflowAdapter` (`src/ev_masre_ai/orchestration/core_adapter.py`) is implemented. Per Phase 8 scope rules, `AI/` was treated as read-only and was **not modified**.

To enable live Core-to-AI HTTP execution, approve adding a thin FastAPI wrapper (e.g. `src/ev_masre_ai/service/app.py`) exposing:

- `GET /internal/v1/health`
- `GET /internal/v1/readiness`
- `POST /internal/v1/investigations` (validates `CoreIncidentPayload`, checks Bearer service token, invokes `CoreWorkflowAdapter.investigate()`, returns `CoreInvestigationResponse` with `X-Contract-Version: 1.0`).

## Mandatory Safety Invariants

Both `CoreInvestigationResponse` and PostgreSQL constraints enforce:

- `approval_required: Literal[True] = True`
- `remediation_executed: Literal[False] = False`
- `RecommendedAction.requires_human_approval: Literal[True] = True`

AI-recommended actions are persisted solely as `remediation_actions` rows with `status="proposed"`, `origin="ai_advisory"`, and `requires_human_approval=True`. No command strings or scripts are executed.

## Known Usage Measurement Limitation

`CoreInvestigationResponse.total_usage` aggregates agent token usage and may include local embedding regex token counts when `LocalHashEmbeddingProvider` runs. Core stores `total_usage` verbatim without fabricating split external-LLM vs. local-embedding counts.

