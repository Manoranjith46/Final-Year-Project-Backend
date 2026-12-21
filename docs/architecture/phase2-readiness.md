# EV-MASRE Backend — Phase 2 Readiness Assessment

> **Phase / Task:** Backend Development Phase 1 — Task 9  
> **Status:** **READY WITH PREREQUISITES** (Do NOT begin Phase 2 until developer review & approval)  
> **Date:** 2026-12-20

---

## 1. Readiness Verdict

**Conditionally Ready for Phase 2 (Repository Scaffolding & Core Foundation).**

The architecture foundation, security model, workflow design, proposed database schema, and ADRs are complete and internally consistent. Phase 2 scaffolding (`pyproject.toml`, config, logging, FastAPI skeleton, health endpoints, and offline test harness) can begin **immediately after developer approval** of the proposed structure and dependencies.

Two items must be resolved **before** Phase 3/4 public API and live AI integration:
1. Supply `EV-MASRE_API_Architecture_Specification_v1.docx` and Frontend repository access to finalize exact `/api/v1` paths and response shapes.
2. Confirm how the AI repository will expose `/internal/v1` (thin FastAPI wrapper around `CoreWorkflowAdapter`).

---

## 2. Decisions Requiring Developer Approval Before Phase 2

1. Approve `src/ev_masre_core/` package layout and proposed dependencies (`fastapi`, `uvicorn[standard]`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `redis`, `argon2-cffi`/`pwdlib`, `pyjwt[crypto]`, `cryptography`).
2. Approve the proposed PostgreSQL 17 schema in [database-design.md](../database/database-design.md).
3. Approve `ADR-0006` through `ADR-0017` (especially proposed ADRs `0006`, `0007`, `0009`, `0012`, `0016`).
4. Confirm Compose file ownership (extend `AI/compose.yaml` vs. create a shared root `compose.yaml`).
5. Confirm whether AI-Core `total_usage` remains unchanged for v1 or adds optional split fields (`external_llm_usage`, `local_embedding_usage`).
6. Confirm telemetry/VCS ownership during investigations (Backend pushes inline snapshots vs. AI pulls directly).

---

## 3. Proposed Phase 2 Task List (Do Not Execute Yet)

1. Initialize `pyproject.toml`, `.python-version` (`3.12`), `.env.example`, `.gitignore`, and `uv.lock` with approved dependencies.
2. Scaffold minimal `src/ev_masre_core/` foundation (`config/`, `observability/`, `shared/`, `main.py`, `worker_main.py`).
3. Implement `/health/live`, `/health/ready`, correlation ID middleware, security headers, and standardized error envelope.
4. Set up SQLAlchemy 2.x async engine, session management, and Alembic baseline configuration (no destructive migrations).
5. Implement initial offline `pytest` suite, Ruff lint/format checks, and strict `mypy` verification.
6. Reconcile exact `/api/v1` paths and DTOs against `EV-MASRE_API_Architecture_Specification_v1.docx` and Frontend repo once accessible.
7. Coordinate with the AI repository on the thin private `/internal/v1` HTTP wrapper specification.

