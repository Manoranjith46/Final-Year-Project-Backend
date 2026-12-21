# Phase 12 Readiness — System Testing & Deployment

## Completed Backend Baseline (Phases 1–11)
- Modular FastAPI backend (`src/ev_masre_core/`) with 16 mounted `/api/v1` routers including WebSocket `/api/v1/ws`.
- PostgreSQL 39-table schema (`alembic heads` = `0002_password_reset_tokens (head)`).
- **91 passed, 5 deselected**, **90.25%** branch+statement coverage, Ruff clean, Mypy strict clean (`134` source files).
- Zero Kafka/Celery, zero direct AI imports in Core, mandatory human approval enforced end-to-end.

## Prerequisites Before Phase 12 System Testing & Deployment
1. Start **Docker Desktop** and run live PostgreSQL (`-m pg_integration`), Redis Streams (`-m redis_integration`), and `alembic check`.
2. Approve adding the thin `/internal/v1` FastAPI wrapper in `d:\Projects\Project\AI` for live Core-to-AI HTTP E2E testing.
3. Obtain the teammate's **Next.js Frontend repository** to execute Tasks 9–10 live integration and production build.
4. Approve an isolated sandbox environment for real `restart_service` / `rollback_deployment` verification.
5. Prepare production deployment manifests, TLS termination, external secrets injection, and backup/restore drills.

