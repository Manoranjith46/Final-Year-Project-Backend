# ADR-0008: Independent Deployable AI Service

- **Status:** Accepted (Boundary Constraint) / Proposed (HTTP Wrapper Implementation)
- **Date:** 2026-12-20

## Context
`ev_masre_ai` currently exists as an importable Python package with an in-process `CoreWorkflowAdapter`. Directly importing it into the backend would couple dependencies, vendor SDKs, Qdrant credentials, and failure domains.

## Decision
Keep the AI subsystem as an **independently deployable service** communicating with backend workers solely through private authenticated `/internal/v1` HTTP APIs. Do **not** import `ev_masre_ai` inside `ev_masre_core`.

## Alternatives Considered
- **In-process Python import of `CoreWorkflowAdapter`:** Rejected by hard constraints #3, #5, and #6.

## Consequences
- **Positive:** Clean security boundary, isolated LLM/Qdrant secrets, independent deployments and scaling, preserved AI repo integrity.
- **Negative:** Requires adding a thin FastAPI `/internal/v1` wrapper in the AI repo (or separate deployable entrypoint) and maintaining mirrored DTO contract tests.

## Compatibility
Enforces hard constraints #3, #5, and #6; preserves all existing AI contracts.

