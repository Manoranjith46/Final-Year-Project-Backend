# ADR-0017: Docker Compose Local Development Environment

- **Status:** Accepted (Architecture Constraint)
- **Date:** 2026-12-20

## Context
`AI/compose.yaml` already defines a reproducible local development stack (`ev-masre-dev`) containing PostgreSQL 17, Redis 7 (`--appendonly yes`), and Qdrant 1.20.4 (pinned digest) bound to `127.0.0.1` with named volumes. Older `DD-HLD.pdf` mentioned Kubernetes/Kind.

## Decision
Standardize local development and integration testing on **Docker Compose**, preserving existing PostgreSQL 17, Redis 7, and Qdrant definitions. Do **not** introduce Kubernetes/Kind infrastructure without explicit project approval.

## Alternatives Considered
- **Local Kubernetes (Kind / Minikube):** Rejected as premature complexity violating scope restrictions.

## Consequences
- **Positive:** Fast onboarding, reproducible local infrastructure, aligned with existing `AI/compose.yaml`.
- **Negative:** Open follow-up decision on whether to extend `AI/compose.yaml` or create a shared root `compose.yaml` when backend containers are added.

## Compatibility
Aligns with existing `AI/compose.yaml` and Phase 1 scope constraints (no Kubernetes).

