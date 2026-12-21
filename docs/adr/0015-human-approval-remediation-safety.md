# ADR-0015: Human Approval and Remediation Safety

- **Status:** Accepted (Architecture Constraint)
- **Date:** 2026-12-20

## Context
Autonomous production remediation carries high blast-radius risk. The AI layer already enforces `approval_required: Literal[True]`, `remediation_executed: Literal[False]`, and `RecommendedAction.requires_human_approval: Literal[True]`.

## Decision
Require **authenticated, unexpired human approval** bound to the exact SHA-256 hash of `(action_type, target_service, parameters)` before executing any allowlisted remediation. Require **post-remediation recovery verification** (`recovery_checks.status == 'passed'`) before automatically marking an incident `resolved`. Prohibit arbitrary shell execution, unrestricted IAM edits, DB deletion, and destructive infra ops.

## Alternatives Considered
- **Auto-executing low-risk AI recommendations without approval:** Rejected by hard constraints #12–#15.

## Consequences
- **Positive:** Strong protection against TOCTOU parameter swaps, prompt injection, and false incident resolution.
- **Negative:** Slightly longer MTTR compared to fully autonomous execution, balanced by dramatically higher safety and auditability.

## Compatibility
Implements hard constraints #12–#15 and preserves all AI-side safety invariants.

