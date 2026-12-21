"""Server-authoritative RBAC role-to-permission matrix (deny-by-default)."""

from __future__ import annotations

from collections.abc import Mapping

ROLE_PERMISSIONS: Mapping[str, frozenset[str]] = {
    "viewer": frozenset(
        {
            "workspace:read",
            "project:read",
            "telemetry:read",
            "incident:read",
            "report:read",
        }
    ),
    "auditor": frozenset(
        {
            "workspace:read",
            "project:read",
            "incident:read",
            "report:read",
            "audit:read",
        }
    ),
    "operator": frozenset(
        {
            "workspace:read",
            "project:read",
            "telemetry:read",
            "incident:read",
            "incident:create",
            "incident:update",
            "investigation:trigger",
            "report:read",
            "report:create",
        }
    ),
    "approver": frozenset(
        {
            "workspace:read",
            "project:read",
            "telemetry:read",
            "incident:read",
            "approval:read",
            "approval:decide",
            "remediation:read",
            "report:read",
        }
    ),
    "lead": frozenset(
        {
            "workspace:read",
            "project:read",
            "project:create",
            "project:update",
            "integration:read",
            "telemetry:read",
            "incident:read",
            "incident:create",
            "incident:update",
            "investigation:trigger",
            "approval:read",
            "approval:decide",
            "remediation:read",
            "remediation:authorize",
            "policy:read",
            "report:read",
            "report:create",
            "audit:read",
        }
    ),
    "admin": frozenset(
        {
            "workspace:read",
            "workspace:update",
            "workspace:delete",
            "workspace:manage_members",
            "project:read",
            "project:create",
            "project:update",
            "project:delete",
            "integration:read",
            "integration:manage",
            "telemetry:read",
            "incident:read",
            "incident:create",
            "incident:update",
            "investigation:trigger",
            "approval:read",
            "approval:decide",
            "remediation:read",
            "remediation:authorize",
            "policy:read",
            "policy:manage",
            "report:read",
            "report:create",
            "audit:read",
        }
    ),
}

# Authority rank strictly for preventing delegated privilege escalation.
ROLE_RANK: Mapping[str, int] = {
    "viewer": 1,
    "auditor": 1,
    "operator": 2,
    "approver": 2,
    "lead": 3,
    "admin": 4,
}


def permissions_for_role(role_name: str) -> frozenset[str]:
    """Return immutable permissions for ``role_name`` (empty set if unknown)."""
    return ROLE_PERMISSIONS.get(role_name.strip().lower(), frozenset())


def has_permission(role_name: str, permission: str) -> bool:
    """Evaluate permission strictly server-side with deny-by-default semantics."""
    return permission in permissions_for_role(role_name)


def can_assign_role(*, actor_role: str, target_role: str) -> bool:
    """Prevent assigning a role higher than the actor's own delegated authority."""
    actor_level = ROLE_RANK.get(actor_role.strip().lower(), 0)
    target_level = ROLE_RANK.get(target_role.strip().lower(), 0)
    if actor_level == 0 or target_level == 0:
        return False
    return target_level <= actor_level
