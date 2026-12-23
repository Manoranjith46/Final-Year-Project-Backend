# Phase 3 — Docker, Compose & Makefile Integration (Backend View)

> **University-Approved Project Title:** Enhancing Operational Productivity and Accuracy in Enterprise Workflows Through Collaborative Multi-Agent AI System Deployment.  
> **Original Approved PICO:** **P:** Low efficiency, high error rate and slow workflows · **I:** Multi-agent AI architecture and RAG-based knowledge access · **C:** Single-Agent AI System · **O:** High accuracy, low latency and automated reporting.

## 1. Summary

- Updated `Backend/compose.yaml` to pass `AI_SERVICE_URL=http://ai-service:8100`, `AI_SERVICE_CONTRACT_VERSION=1.0`, and `AI_SERVICE_TIMEOUT_SECONDS=60.0` explicitly to both `core-api` and `core-worker`.
- Synchronized a dedicated service-to-service `AI_SERVICE_TOKEN` in local `Backend/.env` matching `AI/.env` (never printed or committed).
- Verified live container-to-container connectivity over `ev-masre-network` to `postgres:5432`, `redis:6379`, and `ai-service:8100`.
- Verified full 7-container stack orchestration via root `Makefile` (`make up` → exit `0`, `make health` → exit `0`).

## 2. Independent Backend Execution

```powershell
cd Backend
docker compose --env-file ../.env --env-file .env up -d --build
docker compose ps
docker compose logs
docker compose down
```

*(Note: `--env-file ../.env --env-file .env` supplies `POSTGRES_PASSWORD` for container DNS `DATABASE_URL` because `Backend/.env` intentionally stores host-based `DATABASE_URL`.)*

## 3. Verified Live Evidence

- `ev-masre-core-api` (`ev-masre-core:dev`): `running/healthy`, `/api/v1/system/health` → `200`, `/api/v1/system/readiness` → `200` (`postgres: ok`, `redis: ok`).
- `ev-masre-core-worker` (`ev-masre-core:dev`): `running`, reaches `http://ai-service:8100/internal/v1/health` → `200`.
- Backend → AI auth & contract check: `UNAUTH -> 401`, `AUTH_BAD_VERSION (9.9) -> 400` (zero LLM calls).
- Existing PostgreSQL databases (`ev_masre`: 40 tables, `ev_masre_test`: 40 tables) and Qdrant collection (`ev_masre_rag_demo`: `green`, `points_count: 1`) preserved untouched.

## 4. Phase 4 Prerequisites

- Frontend–Backend API wiring and browser-accessible proxy/CORS verification.
- Optional controlled live LLM provider validation when explicitly approved.

