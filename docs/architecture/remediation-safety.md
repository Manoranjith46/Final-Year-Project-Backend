# EV-MASRE Backend — Remediation Safety & Recovery Policy

> **Phase / Task:** Backend Development Phase 1 — Task 7  
> **Status:** Mandatory Safety Architecture (Hard Constraints #12–#15)  
> **Date:** 2026-12-20

---

## 1. Fundamental Safety Invariants

1. **AI is strictly advisory:** `CoreInvestigationResponse` enforces `approval_required: Literal[True]`, `remediation_executed: Literal[False]`, and `RecommendedAction.requires_human_approval: Literal[True]`.
2. **Backend fail-closed check:** `ai_gateway/` rejects any AI response that violates those invariants or includes unverified evidence citations.
3. **Deterministic policy governs execution:** Human approval alone never bypasses deterministic policy rules, and policy alone never bypasses human approval for allowlisted remediation.
4. **Recovery before resolution:** An incident is marked `resolved` automatically **only after** post-remediation recovery checks confirm baseline health.

---

## 2. Explicit Action Allowlist vs. Prohibited Operations

| Permitted (Allowlisted Only — Proposed Examples) | Strictly **Prohibited** (Never Permitted) |
| :--- | :--- |
| `restart_service` (scoped target service in project) | Arbitrary shell / bash / PowerShell execution |
| `rollback_deployment` (to a previously verified release tag) | Unrestricted IAM / role / policy modification |
| `rollback_config` (revert known config key to prior value) | Database drop, truncate, schema deletion, or bulk delete |
| `scale_service_replicas` (within configured min/max bounds) | Destructive infrastructure teardown (`rm`, destroy volume/cluster) |
| `flush_service_cache` (scoped key prefix only) | Passing raw LLM text directly to any CLI/API |

Any `action_type` not explicitly present in the workspace's active policy allowlist is rejected immediately with `blocked_by_policy` and audited.

---

## 3. Approval Binding & Pre-Execution Re-Evaluation

Before executing **any** remediation action, the backend worker must verify **all** of the following inside a locked transaction:

1. **Approval exists & is `approved`** with required quorum met.
2. **Approval is not expired** (`NOW() < approval_requests.expires_at`).
3. **Exact parameter binding:** Recomputed SHA-256 `params_hash` of `(action_type, target_service, parameters)` equals `approval_requests.action_params_hash` **and** every `approval_decisions.action_params_hash`.
4. **Pre-execution policy re-evaluation:** Re-run the deterministic policy engine against the **current** active workspace policy (protects against policy tightening between approval and execution).
5. **Idempotency claim:** Atomically transition `remediation_actions.status` from `approved` → `executing` using `idempotency_key` so concurrent workers cannot double-execute.
6. **Connector sandbox:** Invoke only the typed, parameterized connector method with bounded timeout and redacted logging.

---

## 4. Post-Remediation Recovery Verification

After a connector reports success:
1. Transition remediation → `verifying_recovery` and incident → `verifying_recovery`.
2. Wait for configurable stabilization delay, then evaluate deterministic health checks (error rate, p95 latency, service health endpoint, resource saturation) against baseline thresholds.
3. Persist immutable `recovery_checks` record (`passed` | `failed` | `inconclusive`).
4. Transition incident → `resolved` **only if `passed`**. Otherwise transition → `needs_attention` and notify SREs.

---

## 5. Safe Development & Evaluation Testing

- Development and demo execution must target **isolated local mock/staging connectors only** (e.g., fake connector adapter recording requested calls without touching real infrastructure).
- Zero live cloud/production remediation calls are permitted in unit, integration, or CI tests.

