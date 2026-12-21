# ADR-0014: Deterministic Policy Enforcement

- **Status:** Accepted (Architecture Constraint)
- **Date:** 2026-12-20

## Context
LLM-generated recommendations are probabilistic and vulnerable to hallucination or prompt injection through telemetry logs, commits, or retrieved documents.

## Decision
Enforce all remediation eligibility, action allowlists, risk classifications, approval quorums, TTLs, and separation-of-duties rules through a **deterministic backend policy engine** (`ev_masre_core/policy/`). Re-evaluate active policy immediately before execution.

## Alternatives Considered
- **Delegating policy checks to an AI/LLM agent:** Rejected due to non-determinism, prompt-injection risk, and hard constraints #12–#13.

## Consequences
- **Positive:** Predictable, testable, auditable safety enforcement independent of LLM behavior.
- **Negative:** Policy rules must be explicitly authored, versioned, and maintained in PostgreSQL.

## Compatibility
Implements hard constraints #12, #13, and #14.

