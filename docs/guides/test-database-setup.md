# EV-MASRE Core Backend — Isolated Test Database Setup Guide

> **Warning:** Never point `TEST_DATABASE_URL` at production, staging, or a shared development database. `tests/integration/test_postgres_integration.py` enforces this guard automatically.

---

## 1. Running Offline Tests (Default)

Default `uv run pytest` requires **no** PostgreSQL or Docker server:

```powershell
uv run pytest --cov=ev_masre_core --cov-report=term-missing
```

Both `live_infra` and `pg_integration` markers are deselected automatically in `pyproject.toml`.

---

## 2. Running Isolated PostgreSQL Integration Tests

When Docker Desktop is running with `ev-masre-dev` PostgreSQL 17:

```powershell
# 1. Create a dedicated disposable database (do NOT reuse shared ev_masre)
docker exec -it <postgres-container> psql -U ev_masre -c "CREATE DATABASE ev_masre_test;"

# 2. Apply migrations to ev_masre_test
$env:DATABASE_URL = "postgresql+asyncpg://ev_masre:<pwd>@localhost:5432/ev_masre_test"
uv run alembic upgrade head

# 3. Run PostgreSQL integration suite
$env:TEST_DATABASE_URL = "postgresql+asyncpg://ev_masre:<pwd>@localhost:5432/ev_masre_test"
uv run pytest -m pg_integration -v

# 4. Verify downgrade/upgrade round trip on the disposable test DB only
uv run alembic downgrade base
uv run alembic upgrade head
```

---

## 3. Synthetic Seed Fixtures

`tests/fixtures/seed.py` (`build_synthetic_seed()`) provides deterministic, repeatable ORM instances across two isolated test workspaces (`alpha-workspace` and `beta-workspace`) with:
- Zero real credentials (uses non-loginable marker `$argon2id$v=19$synthetic-non-loginable-test-fixture-only`)
- Zero real operational telemetry
- Zero default admin accounts
- Never executed automatically at application startup

