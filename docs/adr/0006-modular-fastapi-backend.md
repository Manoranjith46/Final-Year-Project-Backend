# ADR-0006: Modular FastAPI Backend Architecture

- **Status:** Proposed (Pending Phase 1 Approval)
- **Date:** 2026-12-20

## Context
EV-MASRE requires a control-plane backend exposing REST and WebSocket APIs, strict Pydantic validation, async I/O for PostgreSQL/Redis/HTTP calls, and maintainable separation across domains (`auth`, `incidents`, `investigations`, `policy`, `remediation`, `reports`, `audit`) for a final-year university project.

## Decision
Build the backend as a **modular monolith** using **FastAPI** and the `src/ev_masre_core/` package layout, with clear inward dependency direction (`api/workers → application → domain ← infrastructure`).

## Alternatives Considered
- **Multiple microservices:** Rejected due to unnecessary operational, networking, and testing overhead for the project scope.
- **Django / Flask:** Rejected because FastAPI provides native async support, OpenAPI generation, and seamless Pydantic v2 alignment with `ev_masre_ai`.

## Consequences
- **Positive:** Simple local deployment, strong typing, shared transactions across domains, clean evolution path if a module ever needs extraction.
- **Negative:** Requires disciplined import-boundary reviews to prevent cross-module coupling.

## Compatibility
Fully compatible with hard constraint #1, `DD-HLD.pdf`, and existing AI repository Python/Pydantic conventions.

