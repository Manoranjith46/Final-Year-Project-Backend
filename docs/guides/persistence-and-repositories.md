# EV-MASRE Core Backend — Persistence & Repository Architecture

---

## 1. ORM Structure (`src/ev_masre_core/persistence/`)

- `base.py` — `Base`, `NAMING_CONVENTION`, `UUIDPrimaryKeyMixin`, `CreatedAtMixin`, `TimestampMixin`, `utc_now()`.
- `enums.py` — `StrEnum` definitions reconciled with Phase 1 docs and AI contracts (`InvestigationStatus`, `AgentExecutionStatus`, `VerificationVerdict`, `ConfidenceLevel`, etc.).
- `models/` — 38 PostgreSQL 17 ORM tables organized into 6 modules (`identity`, `integrations`, `incidents`, `investigations`, `safety`, `workflow`). Imported centrally via `models/__init__.py` for Alembic.
- `repositories/` — Typed async SQLAlchemy repositories with **zero hidden commits**, bounded pagination (`PaginationParams`, max `200`), and mandatory `workspace_id` (and `project_id` where applicable) predicates.
- `unit_of_work.py` — Explicit `UnitOfWork` grouping all repositories around one `AsyncSession` transaction (atomic domain + outbox + audit writes).

---

## 2. Append-Only & Safety Guarantees

| Guarantee | Database-Enforced (Phase 3) | Follow-Up Hardening (Later Phase) |
| :--- | :--- | :--- |
| AI advisory invariants (`approval_required = TRUE`, `remediation_executed = FALSE`) | `CHECK` constraints on `investigations` | Fail-closed response check in `ai_gateway/` |
| Human approval required for remediations | `CHECK (requires_human_approval = TRUE)` on `remediation_actions` | Policy engine + approval handler enforcement |
| SHA-256 parameter binding | `CHECK (length(...) = 64)` on `params_hash`, `action_params_hash`, `request_hash` | Pre-execution hash recomputation |
| Cross-workspace integrity | Composite FKs `(workspace_id, <fk>)` on child tables | RBAC & membership check in API layer |
| Append-only audit & decision logs | No `updated_at`, no `ON DELETE CASCADE`, no update/delete repo methods | Restricted DB role (`INSERT`/`SELECT` only) & immutability triggers |
| No plaintext secrets | Only `password_hash`, `refresh_token_digest`, AEAD `ciphertext`/`nonce` | Argon2id hashing, SHA-256 digesting, AES-256-GCM encryption |
| No vector duplication | Zero embedding/vector tables in PostgreSQL | Qdrant remains AI-owned |

---

## 3. Repository Mutation Rules

- **Full scoped read/create:** `UserRepository`, `WorkspaceRepository`, `ProjectRepository`, `IncidentRepository`, `EvidenceRepository`, `InvestigationRepository`, `PolicyRepository`, `ApprovalRepository`, `RemediationRepository`, `OutboxRepository`, `JobRepository`, `IdempotencyRepository`, `ReportRepository`.
- **Strictly append-only (no update/delete):** `AuditRepository`, `IncidentRepository.append_event`, `PolicyRepository.append_decision`, `ApprovalRepository.append_decision`, `RemediationRepository.append_recovery_check`.
- **Row-Level Security (RLS):** **Not configured yet** in Phase 3. Tenant isolation currently relies on composite FKs plus mandatory repository `workspace_id` predicates.

