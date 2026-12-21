# ADR-0016: Typed Connector Adapter Architecture

- **Status:** Proposed (Pending Phase 1 Approval)
- **Date:** 2026-12-20

## Context
EV-MASRE integrates with diverse external systems (telemetry, webhooks, and future remediation targets). Hardcoding vendor calls inside workflow or API modules creates tight coupling, SSRF risks, and unsafe mutation paths.

## Decision
Encapsulate every external integration behind a **typed `Protocol` adapter** under `src/ev_masre_core/integrations/connectors/`. Connectors accept strictly validated typed parameters (never raw strings/shell commands), enforce SSRF checks, disable automatic redirects, decrypt credentials in memory only, enforce bounded timeouts, and expose mock/no-op adapters for isolated testing.

## Alternatives Considered
- **Generic shell/HTTP webhook executor:** Rejected due to arbitrary code execution and SSRF exposure.

## Consequences
- **Positive:** Safe allowlisted operations, easy offline mocking, clean secret lifecycle management.
- **Negative:** Each new external target system requires implementing and reviewing a dedicated typed adapter.

## Compatibility
Supports hard constraint #14 and mirrors the AI repo's port/adapter design (`TelemetrySource`, `VcsSource`, `VectorStore`).

