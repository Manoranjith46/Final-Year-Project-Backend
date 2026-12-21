# ADR-0010: PostgreSQL 17 as Authoritative Source of Truth

- **Status:** Accepted (Architecture Constraint)
- **Date:** 2026-12-20

## Context
EV-MASRE manages security-critical records: RBAC, incidents, evidence facts, investigation outcomes, policy decisions, human approvals, remediation attempts, recovery checks, and immutable audit trails. These require ACID transactions and relational integrity.

## Decision
Use **PostgreSQL 17** (already configured in `AI/compose.yaml`) as the **sole authoritative database** for all business, workflow, approval, remediation, and audit state.

## Alternatives Considered
- **Redis as primary store:** Rejected due to durability/queryability limits and hard constraint #9.
- **NoSQL document store (e.g., MongoDB):** Rejected because relational integrity and row-level locking (`SELECT ... FOR UPDATE`) are essential for approvals and outbox workflows.

## Consequences
- **Positive:** Strong consistency, transactional outbox support, reliable relational auditing, mature SQLAlchemy 2.x + Alembic ecosystem.
- **Negative:** Requires disciplined schema migration management.

## Compatibility
Implements hard constraint #7 and matches `AI/compose.yaml` (`postgres:17`).

