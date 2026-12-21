# Phase 12 Security & Remediation Safety Report (Task 7)

## Verified Controls (Offline Automated Tests)
- **Authentication:** Argon2id password hashing, JWT signature/alg-allowlist/issuer/audience/type checks, rotating HttpOnly refresh cookies, CSRF/Origin validation.
- **Authorization & Tenant Isolation:** Deny-by-default RBAC matrix (`viewer`, `auditor`, `operator`, `approver`, `lead`, `admin`), workspace-scoped repository queries across all modules.
- **Private Service Boundary:** OpenAPI verified at **92 HTTP operations**, **`INTERNAL_LEAKED=False`** (zero `/internal/*` routes exposed publicly). Dedicated service Bearer token for `HttpAIGateway`.
- **Audit Surface:** Strictly read-only (`GET` only; zero `PUT`/`PATCH`/`DELETE` routes).
- **Artifact & Export Security:** `LocalArtifactStore` blocks path traversal (`../`), unsupported extensions, >10 MiB payloads, and SHA-256 tampering; `storage_uri` omitted from public API responses; SPSS CSV neutralizes formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`).
- **AI & Remediation Safety:** `approval_required: Literal[True]`, `remediation_executed: Literal[False]`, `RecommendedAction.requires_human_approval: Literal[True]`; arbitrary shell/SQL patterns rejected; explicit deny overrides permissive policy; non-human approvers rejected (`403`); SHA-256 `params_hash` binding enforced before execution; `ExecutorRegistry` has no default fake-success executors.
- **Defect Found & Fixed in Phase 12:** `.dockerignore` excluded `*.md` including `README.md`, breaking `Dockerfile` `COPY README.md ./`. Fixed with `!README.md`.

## Remaining Security Gaps
- Live PostgreSQL concurrency race testing (e.g., parallel approval/execution claims) pending live DB test execution.
- This report is **not** a production security certification.

