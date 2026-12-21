# EV-MASRE Core Backend — RBAC & Authorization Matrix (Phase 4)

Authorization is strictly **server-authoritative** and **deny-by-default**. Client-supplied role names, permission arrays, and unverified JWT claims are never trusted.

---

## 1. Role-to-Permission Matrix

| Permission | `viewer` | `auditor` | `operator` | `approver` | `lead` | `admin` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `workspace:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `workspace:update` | | | | | | ✓ |
| `workspace:delete` *(archive)* | | | | | | ✓ |
| `workspace:manage_members` | | | | | | ✓ |
| `project:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `project:create` | | | | | ✓ | ✓ |
| `project:update` | | | | | ✓ | ✓ |
| `project:delete` *(archive)* | | | | | | ✓ |
| `integration:read` | | | | | ✓ | ✓ |
| `integration:manage` | | | | | | ✓ |
| `telemetry:read` | ✓ | | ✓ | ✓ | ✓ | ✓ |
| `incident:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `incident:create` / `update` | | | ✓ | | ✓ | ✓ |
| `investigation:trigger` | | | ✓ | | ✓ | ✓ |
| `approval:read` / `decide` | | | | ✓ | ✓ | ✓ |
| `remediation:read` | | | | ✓ | ✓ | ✓ |
| `remediation:authorize` | | | | | ✓ | ✓ |
| `policy:read` | | | | | ✓ | ✓ |
| `policy:manage` | | | | | | ✓ |
| `report:read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `report:create` | | | ✓ | | ✓ | ✓ |
| `audit:read` | | ✓ | | | ✓ | ✓ |

*(Note: Holding `admin` never bypasses deterministic policy or human approval requirements for remediation.)*

---

## 2. Scopes & Delegated Authority

- **Cross-workspace isolation:** Accessing another workspace or another workspace's project returns **`404 Not Found`** (masking existence).
- **Delegated role assignment:** Actors can only assign roles whose `ROLE_RANK` is `<=` their own (`viewer`/`auditor`=1, `operator`/`approver`=2, `lead`=3, `admin`=4).
- **Final admin protection:** The last active `admin` of a workspace cannot be demoted or removed (`409 Conflict`).

---

## 3. Reusable FastAPI Dependencies (`src/ev_masre_core/auth/dependencies.py`)

- `get_current_user` — Validates Bearer JWT, session non-revocation, and active account.
- `require_workspace_member()` — Confirms active membership in `workspace_id`.
- `require_workspace_permission(permission)` — Confirms membership + server-side permission.
- `require_project_permission(permission)` — Loads project, verifies owning workspace membership (404 across tenants), resolves optional `project_members` role override, and checks permission.

