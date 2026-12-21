# EV-MASRE Core Backend — Configuration Guide

Configuration is validated via Pydantic Settings in [`src/ev_masre_core/config/settings.py`](../../src/ev_masre_core/config/settings.py).

---

## 1. Environment Selection & Precedence

Supported `ENVIRONMENT` values (strictly parsed — invalid values fail fast with `ConfigurationError`):
- `development` (alias: `dev`)
- `staging` (alias: `stage`)
- `production` (alias: `prod`)
- `test` (alias: `testing`)

Precedence (highest → lowest):
1. **Process environment variables**
2. **Local dotenv file** (`.env.<environment>` or `.env` — **loaded only in `development` and `staging`**)
3. **Environment-specific defaults** (`dev`: `DEBUG=true`, `LOG_LEVEL=DEBUG`, `LOG_FORMAT=text`; `staging`: `DEBUG=false`, `LOG_LEVEL=INFO`, `LOG_FORMAT=json`; `production`: `DEBUG=false`, `LOG_LEVEL=WARNING`, `LOG_FORMAT=json`)

### Production Safeguards

- `ENVIRONMENT=production` declared **solely** inside a `.env` file is **rejected**.
- Local `.env` and `.env.production` files are **never loaded** in production.
- `DATABASE_URL`, `REDIS_URL`, and `ALLOWED_HOSTS` are **mandatory** in production.
- `DEBUG=true`, `DATABASE_ECHO=true`, wildcard CORS (`*`), and wildcard `ALLOWED_HOSTS` (`*`) are **rejected**.
- `TEST` environment rejects any `DATABASE_URL` whose database name contains `prod`.

---

## 2. Environment Variable Reference

| Variable | Type | Default | Notes |
| :--- | :--- | :--- | :--- |
| `ENVIRONMENT` | `development\|staging\|production\|test` | `development` | Strict parse; no silent fallback on invalid input |
| `APP_NAME` | `str` | `EV-MASRE Core Backend` | OpenAPI title & health response metadata |
| `APP_VERSION` | `str` | `0.1.0` | Service version |
| `DEBUG` | `bool` | env-dependent | Must be `false` in `production` |
| `API_V1_PREFIX` | `str` | `/api/v1` | Must start with `/` and not end with `/` |
| `HOST` / `PORT` | `str` / `int` | `127.0.0.1` / `8000` | Server bind address |
| `ALLOWED_HOSTS` | CSV list | `localhost,127.0.0.1,testserver` | Enforced by `TrustedHostMiddleware` |
| `TRUST_PROXY_HEADERS` / `TRUSTED_PROXY_IPS` | `bool` / CSV | `false` / empty | Reserved for reverse-proxy deployments |
| `LOG_LEVEL` | `DEBUG\|INFO\|WARNING\|ERROR\|CRITICAL` | env-dependent | Package logger level |
| `LOG_FORMAT` | `text\|json` | env-dependent | Human-readable dev text or structured UTC JSON |
| `DATABASE_URL` | `SecretStr` | test-only placeholder | `postgresql+asyncpg://` or `postgresql://` |
| `DATABASE_POOL_SIZE` / `DATABASE_MAX_OVERFLOW` | `int` | `5` / `10` | SQLAlchemy async pool sizing |
| `DATABASE_POOL_TIMEOUT_SECONDS` / `DATABASE_CONNECT_TIMEOUT_SECONDS` | `float` | `10.0` / `5.0` | Bounded DB timeouts |
| `DATABASE_ECHO` | `bool` | `false` | Must be `false` in `production` |
| `REDIS_URL` | `SecretStr` | test-only placeholder | `redis://` or `rediss://` |
| `REDIS_CONNECT_TIMEOUT_SECONDS` / `REDIS_SOCKET_TIMEOUT_SECONDS` | `float` | `5.0` / `5.0` | Bounded Redis socket timeouts |
| `READINESS_TIMEOUT_SECONDS` | `float` | `3.0` | Deadline per dependency in `/system/readiness` |
| `SHUTDOWN_TIMEOUT_SECONDS` | `float` | `15.0` | Bounded graceful shutdown deadline |
| `CORS_ALLOWED_ORIGINS` | CSV list | empty | Cannot include `*` with credentials or in `production` |
| `CORS_ALLOW_CREDENTIALS` | `bool` | `true` | Credentialed CORS toggle |
| `MAX_REQUEST_SIZE_BYTES` | `int` | `1048576` (1 MiB) | Enforced on both `Content-Length` & chunked streams |
| `AI_SERVICE_URL` / `AI_SERVICE_TIMEOUT_SECONDS` | `str\|None` / `float` | `None` / `45.0` | Prepared for future private AI integration (unused in Phase 2) |

Templates tracked in Git (safe placeholders only): `.env.example`, `.env.development.example`, `.env.staging.example`, `.env.production.example`.

