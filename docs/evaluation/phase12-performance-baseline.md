# Phase 12 Local Performance Baseline (Task 8)

**Execution Mode:** In-process FastAPI `TestClient` (Windows host, Python 3.12.13, mocked DB/Redis managers — **local offline baseline only**, not live multi-service load test).

| Endpoint | Requests | Throughput (RPS) | Errors | Min (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Max (ms) |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `GET /api/v1/system/health` | 100 | 518.9 | 0 | 1.34 | 1.56 | 3.21 | 3.39 | 7.13 |
| `GET /api/v1/openapi.json` | 100 | 258.4 | 0 | 1.95 | 2.12 | 2.79 | 3.25 | 169.26 |

*No live LLM or high-volume external provider load tests were executed (requires separate approval). No fabricated SLOs or research accuracy claims are made.*

