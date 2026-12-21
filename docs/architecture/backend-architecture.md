# EV-MASRE Backend — System & Component Architecture

> **Phase / Task:** Backend Development Phase 1 — Task 2  
> **Status:** Proposed Target Architecture (Phase 1 Documentation Only)  
> **Date:** 2026-12-20

---

## 1. Architecture Overview & Service Ownership

EV-MASRE separates **control-plane orchestration, persistence, policy, approval, remediation, and audit** (owned by the Backend) from **advisory multi-agent investigation and RAG retrieval** (owned by the independent AI service).

| Component | Status | Owner | Primary Responsibilities |
| :--- | :--- | :--- | :--- |
| **Next.js App Router Frontend** | Existing (unavailable locally; mock data) | Frontend team | Operator dashboard, incident views, evidence & diagnosis inspection, approval submission, reports UI. Calls public `/api/v1` REST and WebSocket endpoints only. |
| **FastAPI Backend API (`ev-masre-core` API)** | **Planned** | Backend | Public `/api/v1` REST API, WebSocket fan-out, auth/JWT/RBAC, workspace/project scoping, request validation, idempotency, transactional incident ingestion + outbox writes, approval intake, audit query. Never runs long LLM investigations synchronously. |
| **Backend Workers (`ev-masre-core` Worker)** | **Planned** | Backend | Separate process(es). Outbox relay to Redis Streams, Redis consumer-group job execution, AI `/internal/v1` invocation & checkpointing, deterministic policy evaluation, allowlisted remediation execution, post-remediation recovery verification, report generation, DLQ handling. |
| **AI Service (`ev-masre-ai` HTTP wrapper + worker)** | AI library **existing**; HTTP wrapper **planned** | AI team | Independently deployable service exposing private authenticated `/internal/v1`. Runs 5-agent workflow (`Telemetry`, `CodeChange`, `Knowledge`, `Diagnosis`, `Verification`), LLM gateway, embedding gateway, RAG retrieval. Strictly **advisory-only** (`approval_required=True`, `remediation_executed=False`). |
| **PostgreSQL 17** | Infra **existing** (`AI/compose.yaml`); schema **planned** | Backend | Authoritative ACID store for users, workspaces, projects, integrations (encrypted creds), watches, incidents, evidence records, investigation metadata, diagnoses, policies, approvals, remediations, recovery checks, reports, audit events, outbox, and job/idempotency records. |
| **Redis 7 (Redis Streams)** | Infra **existing** (`AI/compose.yaml`); streams **planned** | Backend | Background job transport (Streams + consumer groups), outbox dispatch buffer, short-lived rate-limiting counters, distributed coordination/locks, and pub/sub fan-out for WebSocket progress updates. **Never** the sole copy of durable data. |
| **Qdrant (1.20.4)** | Infra **existing** (`AI/compose.yaml`); live wiring **pending** | AI Service | AI-owned vector database storing runbook and historical incident embeddings and payload metadata (`doc_id`, `service`, `scope`, `tenant_id`). Never duplicated into PostgreSQL. |
| **External Telemetry & VCS / Infra Connectors** | Read-only AI adapters **existing** (mocked); backend remediation connectors **planned** | External / Adapters | Read-only telemetry (Prometheus, Loki, OTLP JSON) and VCS (Git CLI, GitHub GET). Backend-only allowlisted remediation connectors (e.g., deployment rollback, service restart, config revert) guarded by policy + approval. |
| **Core ML Models (ML-01A, ML-01B, ML-02)** | Parallel workstream | ML team | Isolation Forest (telemetry anomaly), TF-IDF + Logistic Regression (log anomaly), Random Forest (diagnosis assistance). Out of scope for Phase 1. |

---

## 2. Communication Paths, Auth & Trust Boundaries

| Source → Target | Protocol / Channel | Authentication | Trust Boundary |
| :--- | :--- | :--- | :--- |
| Browser → Frontend | HTTPS | Session / HTTP-only cookie or token | Untrusted public internet → DMZ |
| Frontend → Backend API | HTTPS REST `/api/v1` + WSS `/api/v1/ws` | JWT access token (rotating refresh token); RBAC + workspace/project scope | Public/client boundary → Core API |
| External Alert/Webhook → Backend API | HTTPS POST `/api/v1/webhooks/*` | HMAC-SHA256 signature + timestamp replay check + rate limit | Untrusted external → Core API |
| Backend API → PostgreSQL | TCP (private network, TLS in prod) | Scoped DB role credentials | Core internal data boundary |
| Backend API / Workers → Redis | TCP (private network, AUTH/TLS in prod) | Redis password / ACL | Core internal messaging boundary |
| Backend Workers → AI Service | HTTP/HTTPS private `/internal/v1` | Service-to-service bearer/HMAC token (or mTLS in prod) + `X-Correlation-ID` | Core → AI private service boundary (no public ingress) |
| AI Service → Qdrant | HTTP private (`:6333`) | `QDRANT_API_KEY` (`SecretStr`) | AI internal vector boundary |
| AI Service → LLM Providers | HTTPS outbound | Vendor API key (`SecretStr`) inside `llm_gateway.py` | AI → third-party external API |
| Backend Workers → Remediation Connectors | HTTPS / scoped API | Encrypted connector credentials decrypted in memory only | Core → target infra (allowlisted ops only) |

---

## 3. System Context Diagram

```mermaid
flowchart TB
    SRE["SRE / Developer User"]
    AlertSys["Alerting & Monitoring Systems"]
    LLM["External LLM Providers (Groq, OpenAI, Gemini, Anthropic)"]
    Obs["Telemetry & VCS Sources (Prometheus, Loki, OTLP, GitHub)"]
    Infra["Target Infrastructure (Allowlisted Remediation APIs)"]

    subgraph EV_MASRE["EV-MASRE Platform"]
        FE["Next.js Frontend (Existing, Mock Data)"]
        BE["EV-MASRE Core Backend (API + Workers) [Planned]"]
        AI["EV-MASRE AI Service (5 Agents + RAG) [Library Exists; HTTP Wrapper Planned]"]
    end

    SRE -->|"HTTPS"| FE
    FE -->|"REST /api/v1 + WSS"| BE
    AlertSys -->|"Signed Webhooks"| BE
    BE -->|"Private /internal/v1"| AI
    AI -->|"HTTPS (LLMGateway)"| LLM
    AI -->|"Read-only GET / OTLP"| Obs
    BE -->|"Read-only Watch / Health Probes"| Obs
    BE -->|"Approved Allowlisted Actions Only"| Infra
```

---

## 4. Component Architecture Diagram

```mermaid
flowchart LR
    subgraph Client["Presentation Tier"]
        FE["Next.js App Router"]
    end

    subgraph Core["EV-MASRE Core Backend [Planned]"]
        API["FastAPI API Process\n(/api/v1, Auth, RBAC, WS)"]
        Relay["Outbox Relay Worker"]
        Worker["Job Worker Process\n(Investigation, Policy, Remediation, Recovery)"]
        Policy["Deterministic Policy Engine"]
        Exec["Allowlisted Connector Executor"]
    end

    subgraph Data["Data & Messaging Tier (compose.yaml exists)"]
        PG[("PostgreSQL 17\nAuthoritative Store")]
        RD[("Redis 7\nStreams + Pub/Sub + Locks")]
    end

    subgraph AISvc["AI Service Tier (ev_masre_ai exists)"]
        AIAPI["AI Private API\n(/internal/v1) [Planned]"]
        Orch["IncidentOrchestrator\n(5-Agent Workflow)"]
        QD[("Qdrant 1.20.4\nAI-Owned Vectors")]
    end

    FE -->|"JWT / REST / WSS"| API
    API -->|"ACID TX (Data + Outbox)"| PG
    API -.->|"Subscribe Progress"| RD
    Relay -->|"Poll Unsent Outbox"| PG
    Relay -->|"XADD Jobs"| RD
    Worker -->|"XREADGROUP / XACK"| RD
    Worker -->|"Checkpoints / State / Audit"| PG
    Worker -->|"Service Token /internal/v1"| AIAPI
    AIAPI --> Orch
    Orch --> QD
    Worker --> Policy
    Policy --> Exec
```

---

## 5. Deployment Architecture Diagram (Local Docker Compose)

> Kubernetes is explicitly **out of scope** for Phase 1. Target local development extends the existing `ev-masre-dev` Docker Compose network.

```mermaid
flowchart TB
    subgraph Host["Developer Host (127.0.0.1 loopback bindings)"]
        subgraph Net_Public["Frontend / Public Dev Network"]
            FE_C["frontend (Next.js :3000) [External Repo]"]
            API_C["core-api (FastAPI :8000) [Planned]"]
        end

        subgraph Net_Internal["Internal Backend Network (no host exposure in prod)"]
            WRK_C["core-worker (Python process) [Planned]"]
            PG_C[("postgres:17 (:5432) [Existing]")]
            RD_C[("redis:7-alpine (:6379, AOF) [Existing]")]
        end

        subgraph Net_AI["Private AI Network"]
            AI_C["ai-service (/internal/v1 :8100*) [Planned Wrapper]"]
            QD_C[("qdrant:1.20.4 (:6333) [Existing]")]
        end
    end

    FE_C --> API_C
    API_C --> PG_C
    API_C --> RD_C
    WRK_C --> PG_C
    WRK_C --> RD_C
    WRK_C -->|"Service Auth"| AI_C
    AI_C --> QD_C
```

*\*Port `8100` is illustrative only pending confirmation from `EV-MASRE_API_Architecture_Specification_v1.docx`.*

---

## 6. End-to-End Incident Investigation Sequence

```mermaid
sequenceDiagram
    autonumber
    participant Src as Alert / User
    participant API as FastAPI Backend API
    participant PG as PostgreSQL 17
    participant RD as Redis Streams
    participant WRK as Backend Worker
    participant AI as AI Service (/internal/v1)
    participant FE as Next.js Frontend

    Src->>API: POST /api/v1/incidents (or signed webhook)
    API->>API: Validate auth, scope, idempotency key & deduplication key
    API->>PG: BEGIN: INSERT incident, event, investigation(queued), outbox_event; COMMIT
    API-->>Src: 202 Accepted (incident_id, investigation_id, correlation_id)

    WRK->>PG: Outbox Relay reads unpublished outbox_event
    WRK->>RD: XADD stream:investigations
    WRK->>PG: Mark outbox_event published

    WRK->>RD: XREADGROUP claim job
    WRK->>PG: UPDATE investigation -> running (checkpoint)
    WRK->>RD: PUBLISH progress event (for WS fan-out)
    RD-->>FE: WS update: investigation.running

    WRK->>AI: POST /internal/v1/investigations (CoreIncidentPayload + service token)
    AI->>AI: Stage 1 (Telemetry, CodeChange, Knowledge) -> Diagnosis -> Verification
    AI-->>WRK: CoreInvestigationResponse (approval_required=true, remediation_executed=false)

    WRK->>PG: BEGIN: INSERT evidence, diagnosis, verification, recommended_actions, audit_event; UPDATE status; COMMIT
    WRK->>RD: XACK job
    WRK->>RD: PUBLISH progress event
    RD-->>FE: WS update: investigation.completed (awaiting approval if actions exist)
```

---

## 7. Remediation & Recovery Verification Sequence

```mermaid
sequenceDiagram
    autonumber
    participant SRE as Authorized SRE
    participant API as FastAPI Backend API
    participant PG as PostgreSQL 17
    participant RD as Redis Streams
    participant WRK as Backend Worker
    participant POL as Deterministic Policy Engine
    participant CON as Allowlisted Connector
    participant OBS as Health / Telemetry Probes

    SRE->>API: POST /api/v1/approvals/{id}/decision (approve, bound params hash)
    API->>API: Verify JWT, RBAC, workspace scope, approval not expired
    API->>PG: BEGIN: Verify hash & state; UPDATE approval=approved; INSERT outbox_event(remediation); COMMIT
    API-->>SRE: 202 Accepted

    WRK->>RD: XREADGROUP remediation job
    WRK->>POL: Re-evaluate policy immediately before execution
    alt Policy Denied or Action Not Allowlisted
        POL-->>WRK: DENY (reason)
        WRK->>PG: UPDATE remediation=blocked; INSERT audit_event
        WRK->>RD: XACK
    else Policy Allowed
        WRK->>PG: Check idempotency key; INSERT remediation_attempt(running)
        WRK->>CON: Execute exact allowlisted operation (bounded timeout)
        CON-->>WRK: Execution result (success/failure)
        WRK->>PG: Record execution result; INSERT audit_event; transition -> verifying_recovery
        WRK->>OBS: Poll error rate, latency, service health (bounded window)
        alt Recovery Verified
            OBS-->>WRK: Metrics within healthy baseline
            WRK->>PG: INSERT recovery_check(passed); UPDATE incident=resolved; INSERT audit_event
        else Recovery Failed
            OBS-->>WRK: Anomalies persist
            WRK->>PG: INSERT recovery_check(failed); UPDATE incident=needs_attention; INSERT audit_event
        end
        WRK->>RD: XACK
    end
```

---

## 8. Explicit Boundaries Summary

- **No AI imports in Backend:** `ev_masre_core` must never `import ev_masre_ai`. All interaction uses versioned private HTTP contracts.
- **No autonomous remediation:** Neither the AI service nor any LLM output can approve or execute infrastructure changes.
- **No Kafka / Kubernetes:** Redis Streams handles job transport; Docker Compose handles local dev orchestration.
- **No duplicate vector storage:** Qdrant remains exclusively owned by the AI service.

