# EV-MASRE Backend (`ev-masre-core`)

Control-plane backend for **EV-MASRE — Evidence-Verified Multi-Agent SRE Incident Investigation and Safe Remediation Orchestrator**.

> **University-Approved Project Title:** Enhancing Operational Productivity and Accuracy in Enterprise Workflows Through Collaborative Multi-Agent AI System Deployment.  
> **Original Approved PICO:** **P:** Low efficiency, high error rate and slow workflows · **I:** Multi-agent AI architecture and RAG-based knowledge access · **C:** Single-Agent AI System · **O:** High accuracy, low latency and automated reporting.

> **Current Status:** **Phase 12 — System Testing & Deployment Complete (All 12 Backend Phases Implemented & Offline-Verified; Live Infra/AI HTTP Wrapper/Frontend/ML Pending)**

---

## Quick Start

```powershell
# Install locked runtime + dev dependencies (Python 3.12 + uv)
uv sync --all-groups

# Copy safe environment template (never commit real .env files)
Copy-Item .env.development.example .env.development

# Run offline quality checks & tests (90.28% coverage, 96 passed, 5 deselected)
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run alembic heads
uv run pytest --cov=ev_masre_core --cov-report=term-missing
docker compose config --quiet

# Start local API server
$env:ENVIRONMENT = "development"
uv run uvicorn ev_masre_core.main:get_asgi_app --factory --host 127.0.0.1 --port 8000 --reload

# Start standalone background worker process
$env:ENVIRONMENT = "development"
uv run python -m ev_masre_core.worker_main
```

---

## Documentation Map

### Operational, Security, Persistence & Integration Guides
- [Local Setup Guide](docs/guides/local-setup.md)
- [Configuration Guide](docs/guides/configuration-guide.md)
- [Backend Runbook](docs/guides/backend-runbook.md)
- [Alembic Migration Guide](docs/guides/migration-guide.md)
- [Isolated Test Database Setup Guide](docs/guides/test-database-setup.md)
- [Persistence & Repository Architecture](docs/guides/persistence-and-repositories.md)
- [Authentication & Session Guide](docs/guides/authentication-guide.md)
- [RBAC & Authorization Matrix](docs/guides/rbac-and-authorization.md)
- [External Integrations & Connector Guide](docs/guides/integrations-guide.md)
- [Watch, Telemetry & Incidents Guide](docs/guides/watch-telemetry-incidents.md)
- [Durable Workflows & Workers Guide](docs/guides/durable-workflows-and-workers.md)
- [AI–Core Integration Guide](docs/guides/ai-core-integration.md)
- [Safety, Policy & Approvals Guide](docs/guides/policy-and-approvals.md)
- [Remediation & Recovery Guide](docs/guides/remediation-and-recovery.md)
- [Reports & Audit Guide](docs/guides/reports-and-audit.md)
- [Research Data Dictionary](docs/guides/research-data-dictionary.md)
- [Frontend Integration Guide](docs/guides/frontend-integration-guide.md)
- [University Demo & Research Guide](docs/guides/demo-and-research-guide.md)

### Phase Reports & Logs
- [Phase 1 Completion Report](docs/architecture/phase1-completion-report.md)
- [Phase 2 Completion Report](docs/architecture/phase2-completion-report.md)
- [Phase 3 Completion Report](docs/architecture/phase3-completion-report.md)
- [Phase 4 Completion Report](docs/architecture/phase4-completion-report.md)
- [Phase 5 Completion Report](docs/architecture/phase5-completion-report.md)
- [Phase 6 Completion Report](docs/architecture/phase6-completion-report.md)
- [Phase 7 Completion Report](docs/architecture/phase7-completion-report.md)
- [Phase 7 Readiness Assessment](docs/architecture/phase7-readiness.md)
- [Phase 8 Readiness Assessment](docs/architecture/phase8-readiness.md)
- [Phase 8 Completion Report](docs/architecture/phase8-completion-report.md)
- [Phase 9 Readiness Assessment](docs/architecture/phase9-readiness.md)
- [Phase 9 Completion Report](docs/architecture/phase9-completion-report.md)
- [Phase 10 Readiness Assessment](docs/architecture/phase10-readiness.md)
- [Phase 10 Completion Report](docs/architecture/phase10-completion-report.md)
- [Phase 11 Readiness Assessment](docs/architecture/phase11-readiness.md)
- [Phase 11 Completion Report](docs/architecture/phase11-completion-report.md)
- [Phase 12 Readiness Assessment](docs/architecture/phase12-readiness.md)
- [Phase 12 Completion Report](docs/architecture/phase12-completion-report.md)
- [Phase 12 Security Report](docs/security/phase12-security-report.md)
- [Phase 12 Performance Baseline](docs/evaluation/phase12-performance-baseline.md)
- [Phase 12 Reliability Matrix](docs/architecture/phase12-reliability-matrix.md)
- [ML Integration Readiness](docs/architecture/ml-integration-readiness.md)
- [Chronological Development Log](Logs.md)
