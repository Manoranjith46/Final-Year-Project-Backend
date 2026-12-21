# EV-MASRE Backend — Phase 4 Readiness Assessment

> **Phase:** Transition from Phase 3 (Database & Persistence) → Phase 4 (Authentication & Authorization)  
> **Status:** **READY FOR PHASE 4** (Recommend running live PG migration check first when Docker Desktop starts)  
> **Date:** 2026-12-20

---

## 1. Readiness Verdict

The persistence layer is complete, offline-verified (**94.32%** coverage, strict Mypy clean, Ruff clean), and ready to support Phase 4 Authentication & Authorization:
- `users`, `roles`, `permissions`, `role_permissions`, `user_sessions` (SHA-256 `refresh_token_digest` only), `workspaces`, `workspace_members`, `projects`, and `project_members` are implemented.
- Async `UserRepository`, `WorkspaceRepository`, `ProjectRepository`, `AuditRepository`, and `UnitOfWork` are ready.
- Alembic migration `0001_initial_schema` forms a clean single-head chain.

---

## 2. Recommended Pre-Phase-4 Check

1. Start Docker Desktop, create an isolated `ev_masre_test` database, run `uv run alembic upgrade head`, run `uv run pytest -m pg_integration -v`, and verify `downgrade base` → `upgrade head`.
2. Approve adding auth-only dependencies (`argon2-cffi` or `pwdlib[argon2]`, `pyjwt[crypto]`, `cryptography`).
3. Confirm Frontend auth expectations (HTTP-only cookie vs. Bearer header) once the Frontend repository is accessible.

---

## 3. Proposed Phase 4 Task List (Do Not Execute Yet)

1. Add approved Argon2id password hashing and JWT access/refresh signing utilities.
2. Implement rotating refresh-token session lifecycle (`user_sessions` with family reuse detection).
3. Implement `/api/v1/auth/*` endpoints (`register`, `login`, `refresh`, `logout`, `me`).
4. Implement RBAC permission checker and FastAPI workspace/project membership guards.
5. Add security audit events for login success/failure, refresh reuse, logout, and RBAC denials.
6. Add comprehensive offline and integration tests covering auth flows, token revocation, and cross-tenant isolation.
7. Update documentation, `README.md`, and `Logs.md`.

