"""Integration-level READ/ACTION permission definitions and resource-scope guards."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from ev_masre_core.shared.errors import ForbiddenError


class ReadPermission(StrEnum):
    """Permitted Phase 5 read-only integration capabilities."""

    METRICS_READ = "metrics:read"
    LOGS_READ = "logs:read"
    GIT_READ = "git:read"
    DEPLOYMENTS_READ = "deployments:read"
    RESOURCES_READ = "resources:read"


class ActionPermission(StrEnum):
    """Metadata-only future ACTION permissions (NEVER executed in Phase 5)."""

    SERVICE_RESTART = "service:restart"
    DEPLOYMENT_ROLLBACK = "deployment:rollback"


ALL_READ_PERMISSIONS = frozenset(p.value for p in ReadPermission)
ALL_ACTION_PERMISSIONS = frozenset(p.value for p in ActionPermission)


def check_read_permission(
    permissions_scope: Mapping[str, Any],
    required: ReadPermission,
) -> None:
    """Enforce deny-by-default integration read permission."""
    granted = set(permissions_scope.get("read", []))
    if required.value not in granted:
        raise ForbiddenError(
            f"Integration does not grant '{required.value}' permission.",
            code="integration_permission_denied",
            details={"required_permission": required.value},
        )


def reject_action_execution(action_name: str) -> None:
    """Hard Phase 5 safeguard blocking any infrastructure-changing action."""
    raise ForbiddenError(
        f"Action '{action_name}' cannot be executed in Phase 5 "
        "(requires deterministic policy and human approval in later phases).",
        code="action_execution_forbidden",
    )


def validate_service_in_scope(
    scoped_resources: Mapping[str, Any],
    service_name: str,
) -> None:
    """Reject queries targeting services outside the integration's registered scope."""
    allowed = scoped_resources.get("services")
    if allowed is None:
        return
    allowed_set = {str(s).strip() for s in allowed if str(s).strip()}
    if allowed_set and service_name.strip() not in allowed_set:
        raise ForbiddenError(
            "Requested service is outside this integration's authorized scope.",
            code="resource_out_of_scope",
        )


def validate_repository_in_scope(
    scoped_resources: Mapping[str, Any],
    owner: str,
    repo: str,
) -> None:
    """Reject GitHub queries targeting repositories outside the registered scope."""
    allowed = scoped_resources.get("repositories")
    if allowed is None:
        return
    target = f"{owner.strip()}/{repo.strip()}".lower()
    allowed_set = {str(r).strip().lower() for r in allowed if str(r).strip()}
    if allowed_set and target not in allowed_set:
        raise ForbiddenError(
            "Requested repository is outside this integration's authorized scope.",
            code="resource_out_of_scope",
        )
