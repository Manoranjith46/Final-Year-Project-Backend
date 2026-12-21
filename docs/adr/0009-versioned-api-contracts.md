# ADR-0009: Versioned Public and Private API Contracts

- **Status:** Proposed (Pending Reconciliation with `EV-MASRE_API_Architecture_Specification_v1.docx`)
- **Date:** 2026-12-20

## Context
Frontend clients and internal backend-to-AI communication evolve on separate schedules and need clear compatibility guarantees, standardized error envelopes, and safe deprecation paths.

## Decision
Use explicit major path versioning:
- Public REST/WS API: `/api/v1`
- Private AI service API: `/internal/v1`
Breaking changes require a new major version prefix (`/api/v2`, `/internal/v2`). Non-breaking additive optional fields are allowed within `v1`.

## Alternatives Considered
- **Unversioned paths or header-only versioning:** Rejected as harder to route, debug, and document in OpenAPI and proxies.

## Consequences
- **Positive:** Explicit compatibility boundaries, easy reverse-proxy isolation of `/internal/v1`.
- **Negative:** Duplicate schema maintenance during major-version transitions.

## Compatibility
Aligned with hard constraints #4 and #5; exact endpoint paths remain provisional pending `EV-MASRE_API_Architecture_Specification_v1.docx`.

