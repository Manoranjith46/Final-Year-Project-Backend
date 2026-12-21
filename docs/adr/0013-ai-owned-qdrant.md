# ADR-0013: AI-Owned Qdrant Vector Database

- **Status:** Accepted (Architecture Constraint)
- **Date:** 2026-12-20

## Context
The older `DD-HLD.pdf` suggested PostgreSQL with `pgvector`, whereas the verified AI implementation (`AI/docs/adr/0005-vector-store-selection.md`, `QdrantVectorStore`, and `AI/compose.yaml`) standardized on **Qdrant 1.20.4** for RAG retrieval.

## Decision
Keep **Qdrant** as the **AI-owned** vector database for runbooks, historical incidents, and embeddings. Do **not** duplicate embeddings or vector collections in PostgreSQL (`pgvector` is not used). Backend stores only lightweight provenance references (`doc_id`, `chunk_id`, `locator`, `checksum`).

## Alternatives Considered
- **PostgreSQL + `pgvector`:** Rejected to avoid conflicting with AI ADR-0005 and duplicating vector storage across service boundaries.

## Consequences
- **Positive:** Preserves AI service autonomy and existing `QdrantVectorStore` implementation; keeps backend DB lean and relational.
- **Negative:** Knowledge indexing/sync requires calling the AI service's planned `/internal/v1/knowledge/sync` endpoint.

## Compatibility
Implements hard constraint #10 and aligns with AI ADR-0005.

