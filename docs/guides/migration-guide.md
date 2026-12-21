# EV-MASRE Core Backend — Alembic Migration Guide

> **Current Head Revision:** `0001_initial_schema` (38 tables, 79 FKs, 34 unique constraints, 54 check constraints, 34 indexes)  
> **Note:** Migrations are **never** executed automatically during FastAPI application startup.

---

## 1. Safety Rules

- **Never** run destructive downgrades, drops, or resets against staging, production, or shared development databases.
- Always run migration round-trip tests (`upgrade head` → `downgrade base` → `upgrade head`) against an **isolated disposable test database** whose name explicitly contains `test`.
- Never commit credentials inside migration scripts. `migrations/env.py` reads `DATABASE_URL` via `load_settings()`.

---

## 2. Standard Commands

```powershell
# Inspect migration heads (must show a single head)
uv run alembic heads

# Inspect revision chain
uv run alembic history

# Generate offline PostgreSQL DDL SQL without touching a database
uv run alembic upgrade head --sql

# Apply migrations to an explicitly targeted database
$env:ENVIRONMENT = "development"
uv run alembic upgrade head

# Create a new revision after ORM model edits (always hand-review output!)
uv run alembic revision --autogenerate -m "describe_change"

# Round-trip downgrade/upgrade (DISPOSABLE TEST DATABASE ONLY!)
$env:DATABASE_URL = "postgresql+asyncpg://ev_masre:<pwd>@localhost:5432/ev_masre_test"
uv run alembic downgrade base
uv run alembic upgrade head
```

---

## 3. Immutable Snapshot Strategy

`migrations/versions/0001_initial_schema.py` is a **self-contained snapshot** containing explicit PostgreSQL DDL strings (`UPGRADE_STATEMENTS` / `DOWNGRADE_STATEMENTS`). It does **not** import live `Base.metadata`, ensuring future ORM model changes can never retroactively mutate historical migration revisions.

