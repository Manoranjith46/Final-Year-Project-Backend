# EV-MASRE Core Backend — Local Setup Guide

> **Scope:** Phase 2 Backend Foundation (FastAPI, Settings, Logging, Error Envelope, PostgreSQL/Redis Lifecycle, System Health).

---

## 1. Prerequisites

- **Python 3.12** (`>=3.12,<3.14`)
- **`uv`** package manager (`uv --version`)
- **Docker Desktop** (optional for offline unit tests; required for container build & live PostgreSQL/Redis checks)

---

## 2. Native Host Setup

```powershell
# 1. Install pinned Python 3.12 (if not already installed)
uv python install 3.12

# 2. Create .venv and install locked runtime + dev dependencies
uv sync --all-groups

# 3. Copy safe environment template (NEVER commit .env.development)
Copy-Item .env.development.example .env.development
# Edit .env.development with your local non-production password

# 4. Run offline tests & quality checks
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run pytest --cov=ev_masre_core --cov-report=term-missing
```

---

## 3. Running Locally (Native Host)

```powershell
$env:ENVIRONMENT = "development"
uv run uvicorn ev_masre_core.main:get_asgi_app --factory --host 127.0.0.1 --port 8000 --reload
```

Interactive OpenAPI docs (disabled automatically in `production`):
- Swagger UI: `http://127.0.0.1:8000/api/v1/docs`
- ReDoc: `http://127.0.0.1:8000/api/v1/redoc`
- Liveness: `http://127.0.0.1:8000/api/v1/system/health`
- Readiness: `http://127.0.0.1:8000/api/v1/system/readiness`

---

## 4. Native Host vs. Docker Container URLs

| Dependency | Native Host (`uv run uvicorn`) | Docker Container (`compose.yaml`) |
| :--- | :--- | :--- |
| PostgreSQL 17 | `postgresql+asyncpg://ev_masre:<pwd>@localhost:5432/ev_masre` | `postgresql+asyncpg://ev_masre:<pwd>@postgres:5432/ev_masre` |
| Redis 7 | `redis://localhost:6379/0` | `redis://redis:6379/0` |
| Future AI Service | `http://localhost:8100` | `http://ai-service:8100` |

> Inside a Docker container, `localhost` refers to the container itself — **always** use Compose service DNS names (`postgres`, `redis`) when running inside Docker.

---

## 5. Docker Compose Development Container

`compose.yaml` in this repository runs **only** `core-api` and attaches to the existing `ev-masre-dev_default` network managed by `AI/compose.yaml`. It does **not** duplicate PostgreSQL, Redis, or Qdrant containers.

```powershell
# Validate Compose syntax without exposing secrets
docker compose config --quiet

# Build backend image independently of AI/Frontend repos
docker build -t ev-masre-core:dev .

# Start only core-api (requires existing ev-masre-dev_default network)
docker compose up -d core-api
```

> Never run `docker compose down -v` on shared infrastructure.

