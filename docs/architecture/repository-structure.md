# EV-MASRE Backend — Repository & Module Architecture

> **Phase / Task:** Backend Development Phase 1 — Task 3  
> **Status:** Proposed Structure (No Application Modules Created Yet)  
> **Date:** 2026-12-20

---

## 1. Layout Decision

Because `d:/Projects/Project/Backend/` is currently empty (only `.git/` exists), no competing layout convention is present. Mirroring the AI repository's `src/` package layout (`src/ev_masre_ai/`), the backend adopts:

```text
src/ev_masre_core/
```

---

## 2. Proposed Repository Tree

```text
Backend/
├── pyproject.toml                  # Dependencies, Hatchling build, Ruff, Mypy, Pytest config
├── uv.lock                         # Reproducible lockfile (created in Phase 2)
├── .python-version                 # 3.12 (aligned with AI repo)
├── .env.example                    # Non-secret placeholders only
├── .gitignore                      # Excludes .env, .venv, caches, coverage
├── README.md                       # Project overview & documentation map
├── Logs.md                         # Chronological development log (separate from runtime logs)
├── alembic.ini                     # Proposed (Phase 2/3)
├── migrations/                     # Alembic schema revisions (created in later phase)
├── docs/
│   ├── adr/                        # Architecture Decision Records (0006–0017)
│   ├── api/                        # API contract review, endpoint inventory, AI-Core contract
│   ├── architecture/               # Baseline, backend, repo, workflow, security, phase reports
│   └── database/                   # DB design, ERD, data ownership
├── tests/
│   ├── conftest.py
│   ├── unit/                       # Pure domain, policy, state machine, schema tests
│   ├── integration/                # DB/Redis/mocked-AI tests (offline or isolated testcontainers)
│   └── contract/                   # Public API & AI-Core contract conformance tests
└── src/
    └── ev_masre_core/
        ├── __init__.py
        ├── main.py                 # FastAPI app factory & lifespan (API process entry point)
        ├── worker_main.py          # Worker process entry point (outbox relay + job consumers)
        ├── config/                 # Pydantic Settings, env validation, SecretStr, safe_summary()
        ├── api/
        │   ├── v1/                 # Public REST routers (/api/v1/*) & dependency wiring
        │   ├── middleware/         # Correlation ID, request logging, security headers, error envelope
        │   └── ws/                 # WebSocket manager & Redis Pub/Sub fan-out
        ├── auth/                   # Users, password hashing, JWT access/refresh rotation, RBAC
        ├── workspaces/             # Workspaces, projects, membership & tenant isolation guards
        ├── integrations/           # Connector registry, encrypted credential vault adapter, webhooks
        │   └── connectors/         # Allowlisted read/remediation connector adapters (isolated)
        ├── watch/                  # Watch sessions, checkpoints, anomaly trigger intake
        ├── telemetry/              # Read-only telemetry ingestion/proxy & snapshot normalization
        ├── incidents/              # Incidents, events, deduplication, evidence & evidence bundles
        ├── investigations/         # Investigation runs, agent execution metadata, diagnoses, verdicts
        ├── ai_gateway/             # Private HTTP client for AI /internal/v1 (NO ev_masre_ai imports)
        ├── workflows/              # State machines, transactional outbox, checkpoints, retry/DLQ
        ├── policy/                 # Deterministic policy engine & approval request/decision workflows
        ├── remediation/            # Allowlisted remediation actions, executor, recovery verification
        ├── reports/                # Automated incident report generation & immutable audit events
        ├── workers/                # Redis Streams consumer groups, handlers, graceful shutdown
        ├── persistence/            # SQLAlchemy 2.x async engine, sessions, ORM models, repositories
        ├── observability/          # Structured JSON logging, secret redaction, tracing, metrics
        └── shared/                 # Common types, pagination, error taxonomy, clock, UUID helpers
```

> **Note:** Per Phase 1 scope restrictions, **none** of the empty Python application modules above have been created yet.

---

## 3. Clean Layering & Dependency Direction

Within each domain module (e.g., `incidents/`, `policy/`, `remediation/`), dependencies flow strictly inward:

```mermaid
flowchart TB
    API["API / Worker Entry Layer\n(api/v1, api/ws, workers)"]
    APP["Application / Service Layer\n(use cases, orchestration, transactions)"]
    DOM["Domain Layer\n(entities, value objects, state machines, policy rules)"]
    INFRA["Infrastructure Adapters\n(persistence/, ai_gateway/, integrations/connectors/, redis)"]

    API --> APP
    APP --> DOM
    APP --> INFRA
    INFRA --> DOM
```

### Boundary Rules

1. **No circular imports:** Domain modules never import from `api/`, `workers/`, or sibling adapters directly.
2. **Ports & adapters:** Application services depend on typed `Protocol` interfaces (e.g., `IncidentRepository`, `AIGatewayClient`, `RemediationConnector`, `SecretCipher`) implemented in infrastructure adapters.
3. **No direct AI coupling:** `ai_gateway/` communicates exclusively over versioned private HTTP (`/internal/v1`) with strict Pydantic validation. Zero imports from `ev_masre_ai`.
4. **No provider leakage:** External connector SDKs and HTTP clients live strictly inside `integrations/connectors/` and `ai_gateway/`.
5. **No business logic in routers:** `api/v1/` validates HTTP inputs, resolves auth/scope dependencies, calls application services, and maps domain responses/errors to HTTP status codes.
6. **Transactional boundary ownership:** Application services own the Unit of Work (PostgreSQL transaction spanning entity mutation + outbox event + audit event).

---

## 4. Proposed Development Toolchain

No packages have been installed in Phase 1. The table below aligns with the AI repository where applicable and flags backend-specific additions as proposals.

| Tool / Package | Role | Alignment with AI Repo | Approval Status |
| :--- | :--- | :--- | :--- |
| **Python `3.12` (`>=3.12,<3.14`)** | Runtime | Matches `AI/.python-version` | **Aligned** |
| **`uv`** | Env, dependency & lockfile management | Matches `AI/uv.lock` | **Aligned** |
| **`pydantic` v2 & `pydantic-settings`** | Schemas & env config | Matches `AI/pyproject.toml` | **Aligned** |
| **`httpx`** | Async HTTP client (AI gateway, connectors) | Matches `AI/pyproject.toml` | **Aligned** |
| **`pytest`, `pytest-asyncio`, `pytest-cov`** | Testing & coverage | Matches `AI/pyproject.toml` | **Aligned** |
| **`ruff`** | Linting, formatting, Google docstrings, security (`S`) | Matches `AI/pyproject.toml` | **Aligned** |
| **`mypy` (`strict = true`, `pydantic.mypy`)** | Static typing | Matches `AI/pyproject.toml` | **Aligned** |
| **`fastapi` + `uvicorn[standard]`** | Public REST API & WebSockets | Backend-specific (per hard constraint #1) | **Proposed** (install in Phase 2) |
| **`sqlalchemy[asyncio]` 2.x + `asyncpg`** | Async PostgreSQL ORM & driver | Backend-specific (per hard constraint #7) | **Proposed** (install in Phase 2) |
| **`alembic`** | Schema migrations | Backend-specific | **Proposed** (install in Phase 2) |
| **`redis` (`redis.asyncio`)** | Redis Streams, pub/sub, locks | Backend-specific (per hard constraint #8) | **Proposed** (install in Phase 2) |
| **Password hashing (`argon2-cffi` or `pwdlib[argon2]`)** | Argon2id password hashing | Backend-specific | **Proposed** (approval needed in Phase 2) |
| **JWT (`pyjwt[crypto]` or `joserfc`)** | Access/refresh token signing & verification | Backend-specific | **Proposed** (approval needed in Phase 2) |
| **Encryption (`cryptography`)** | AEAD (AES-256-GCM / Fernet) credential encryption | Backend-specific | **Proposed** (approval needed in Phase 2) |

---

## 5. Quality & Convention Targets (Phase 2+)

- `ruff check .` and `ruff format --check .` clean (line length `100`, Google docstrings, `S` security rules).
- `mypy src tests` passing under `strict = true` with `pydantic.mypy`.
- `pytest` with `asyncio_mode = "auto"`, offline by default (no live LLM/DB/Redis required in unit tests).
- Explicit `Logs.md` entry per completed development task; runtime JSON logs strictly separate with secret redaction.

