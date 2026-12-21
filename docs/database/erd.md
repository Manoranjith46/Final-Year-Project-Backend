# EV-MASRE Backend — Entity-Relationship Diagram (Proposed)

> **Phase / Task:** Backend Development Phase 1 — Task 5 *(Reconciled with Phase 3 38-table ORM)*  
> **Status:** **Implemented in ORM (`0001_initial_schema`) — Pending Live PostgreSQL Verification**  
> **Date:** 2026-12-20

```mermaid
erDiagram
    USERS ||--o{ USER_SESSIONS : has
    USERS ||--o{ WORKSPACE_MEMBERS : joins
    WORKSPACES ||--o{ WORKSPACE_MEMBERS : contains
    ROLES ||--o{ WORKSPACE_MEMBERS : assigns
    ROLES ||--o{ ROLE_PERMISSIONS : grants
    PERMISSIONS ||--o{ ROLE_PERMISSIONS : included_in

    WORKSPACES ||--o{ PROJECTS : organizes
    PROJECTS ||--o{ PROJECT_MEMBERS : scopes
    USERS ||--o{ PROJECT_MEMBERS : member_of

    WORKSPACES ||--o{ INTEGRATIONS : configures
    INTEGRATIONS ||--o{ INTEGRATION_CREDENTIALS : encrypts
    PROJECTS ||--o{ WATCH_SESSIONS : monitors
    INTEGRATIONS ||--o{ WATCH_SESSIONS : feeds
    WATCH_SESSIONS ||--|| WATCH_CHECKPOINTS : tracks

    PROJECTS ||--o{ INCIDENTS : owns
    INCIDENTS ||--o{ INCIDENT_EVENTS : logs
    INCIDENTS ||--o{ EVIDENCE_BUNDLES : collects
    EVIDENCE_BUNDLES ||--o{ EVIDENCE_RECORDS : contains

    INCIDENTS ||--o{ INVESTIGATIONS : triggers
    INVESTIGATIONS ||--o{ AGENT_EXECUTION_RUNS : executes
    INVESTIGATIONS ||--o{ DIAGNOSES : produces
    INVESTIGATIONS ||--|| VERIFICATION_RESULTS : verifies
    INVESTIGATIONS ||--o| EVIDENCE_BUNDLES : references

    WORKSPACES ||--o{ POLICIES : defines
    POLICIES ||--o{ POLICY_DECISIONS : evaluates
    INCIDENTS ||--o{ REMEDIATION_ACTIONS : proposes
    INVESTIGATIONS ||--o{ REMEDIATION_ACTIONS : recommends
    REMEDIATION_ACTIONS ||--o{ POLICY_DECISIONS : checked_by
    REMEDIATION_ACTIONS ||--o{ APPROVAL_REQUESTS : requires
    APPROVAL_REQUESTS ||--o{ APPROVAL_DECISIONS : records
    USERS ||--o{ APPROVAL_DECISIONS : decides
    REMEDIATION_ACTIONS ||--o{ RECOVERY_CHECKS : verified_by

    INCIDENTS ||--o{ REPORTS : summarizes
    WORKSPACES ||--o{ AUDIT_EVENTS : audits
    WORKSPACES ||--o{ OUTBOX_EVENTS : publishes
```

> **Note:** `JOB_RECORDS` and `IDEMPOTENCY_KEYS` are operational coordination tables scoped optionally by `workspace_id`. Vector embeddings live exclusively inside AI-owned **Qdrant** and are deliberately omitted from the PostgreSQL ERD.

