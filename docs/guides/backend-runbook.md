# EV-MASRE Core Backend — Operational Runbook (Phase 2)

---

## 1. Infrastructure Ownership

| Component | Owner | Managed By | Phase 2 Operations Allowed |
| :--- | :--- | :--- | :--- |
| `core-api` (FastAPI) | Backend | `Backend/compose.yaml` or `uv run uvicorn` | Start, probe health/readiness, inspect logs |
| `postgres:17` | Shared Infra (Backend authoritative) | `AI/compose.yaml` (`ev-masre-dev`) | **Read-only `SELECT 1` only** |
| `redis:7-alpine` | Shared Infra (Backend transport) | `AI/compose.yaml` (`ev-masre-dev`) | **Read-only `PING` only** |
| `qdrant:1.20.4` | AI Service | `AI/compose.yaml` (`ev-masre-dev`) | Not probed by Core Backend in Phase 2 |

---

## 2. Health & Readiness Endpoints

- **Liveness:** `GET /api/v1/system/health`
  - Returns `200 OK` without querying PostgreSQL or Redis.
  - Use for container/orchestrator liveness probes.
- **Readiness:** `GET /api/v1/system/readiness`
  - Runs bounded `SELECT 1` (PostgreSQL) and `PING` (Redis).
  - Returns `200 OK` (`"status": "ready"`) when both succeed.
  - Returns `503 Service Unavailable` (`"status": "not_ready"`) if either fails or times out; dependency entries report `"ok"` or `"unavailable"` without leaking URLs or credentials.

---

## 3. Opt-In Live Local Infrastructure Verification

Default `uv run pytest` is **100% offline**. To verify read-only connectivity against your local Docker dev PostgreSQL and Redis:

```powershell
$env:ENVIRONMENT = "development"
uv run pytest -m live_infra -v
```

To verify Alembic migrations and PostgreSQL constraints against an isolated disposable `*_test` database (never shared dev/staging/prod), see [test-database-setup.md](test-database-setup.md) and [migration-guide.md](migration-guide.md):

```powershell
uv run alembic heads
uv run alembic history
$env:TEST_DATABASE_URL = "postgresql+asyncpg://ev_masre:<pwd>@localhost:5432/ev_masre_test"
uv run pytest -m pg_integration -v
```

---

## 4. Troubleshooting

| Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| `ConfigurationError: Invalid ENVIRONMENT` | Unrecognized value in `ENVIRONMENT` | Set `development`, `staging`, `production`, or `test`. |
| `ConfigurationError: ENVIRONMENT=production must be set in the process environment` | Production set solely inside `.env` | Inject `ENVIRONMENT=production` and secrets via process env / orchestrator. |
| `400 Invalid host header` | Request `Host` not in `ALLOWED_HOSTS` | Add expected hostname to `ALLOWED_HOSTS` (avoid `*`). |
| `413 request_too_large` | Body exceeded `MAX_REQUEST_SIZE_BYTES` | Verify payload size or adjust limit safely. |
| `503` on `/api/v1/system/readiness` with `postgres: unavailable` | DB stopped, wrong password, or `localhost` used inside container | Check `AI/compose.yaml` status; use `postgres:5432` inside Docker, `localhost:5432` on host. |
| `503` on `/api/v1/system/readiness` with `redis: unavailable` | Redis stopped or wrong host/port | Check Redis container; use `redis:6379` inside Docker, `localhost:6379` on host. |
| `uv run` picks wrong Python | Unconfigured system Python | Ensure Python 3.12 is installed via `uv python install 3.12`. |

