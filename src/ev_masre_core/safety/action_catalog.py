"""Deterministic action catalog, allowlist, and strict parameter validation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ACTION_CATALOG_VERSION = "1.0"

_SAFE_IDENTIFIER = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
_FORBIDDEN_SUBSTRINGS = (
    "shell",
    "bash",
    "sh -c",
    "powershell",
    "cmd.exe",
    "eval(",
    "exec(",
    "drop table",
    "drop database",
    "delete from",
    "rm -rf",
    "iam:",
)


class RestartServiceParams(BaseModel):
    """Typed, restricted parameters for restarting an authorized service."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    service_name: str = Field(..., min_length=1, max_length=128)
    grace_period_seconds: int = Field(default=30, ge=5, le=300)


class RollbackDeploymentParams(BaseModel):
    """Typed, restricted parameters for rolling back an authorized deployment."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    service_name: str = Field(..., min_length=1, max_length=128)
    target_revision: str = Field(..., min_length=1, max_length=128)


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """Allowlisted action metadata declared by the backend (never from AI text)."""

    action_type: str
    provider_type: str
    target_resource_type: str
    required_capability: str
    required_permission: str
    base_risk_level: str
    requires_human_approval: bool
    executor_implemented: bool  # Always False in Phase 9 (reserved for Phase 10).
    params_model: type[BaseModel]
    description: str


ACTION_CATALOG: dict[str, ActionDefinition] = {
    "restart_service": ActionDefinition(
        action_type="restart_service",
        provider_type="container_api",
        target_resource_type="service",
        required_capability="service_restart",
        required_permission="action:restart_service",
        base_risk_level="medium",
        requires_human_approval=True,
        executor_implemented=False,
        params_model=RestartServiceParams,
        description="Restart an explicitly allowlisted service within integration scope.",
    ),
    "rollback_deployment": ActionDefinition(
        action_type="rollback_deployment",
        provider_type="github",
        target_resource_type="deployment",
        required_capability="deployment_rollback",
        required_permission="action:rollback_deployment",
        base_risk_level="high",
        requires_human_approval=True,
        executor_implemented=False,
        params_model=RollbackDeploymentParams,
        description="Roll back an authorized deployment to a known-good target revision.",
    ),
}


def compute_canonical_params_hash(
    *,
    action_type: str,
    target_service: str,
    parameters: dict[str, Any],
    catalog_version: str = ACTION_CATALOG_VERSION,
) -> str:
    """Compute a deterministic SHA-256 hex digest binding action, target, and params."""
    canonical = json.dumps(
        {
            "catalog_version": catalog_version,
            "action_type": action_type.strip(),
            "target_service": target_service.strip(),
            "parameters": parameters,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _contains_forbidden_command(value: Any) -> bool:
    serialized = json.dumps(value, default=str).lower()
    return any(tok in serialized for tok in _FORBIDDEN_SUBSTRINGS)


def validate_allowlisted_action(
    *,
    action_type: str,
    target_service: str,
    parameters: dict[str, Any],
) -> tuple[ActionDefinition, dict[str, Any]]:
    """Validate action membership, safe target identifier, and strict parameter schema.

    Raises:
        ValueError: If the action is not allowlisted, contains forbidden command
            strings, or fails strict typed parameter validation.
    """
    cleaned_type = action_type.strip()
    if cleaned_type not in ACTION_CATALOG:
        raise ValueError(f"Action type '{cleaned_type}' is not in the allowlist.")
    if not _SAFE_IDENTIFIER.match(target_service.strip()):
        raise ValueError("Target service identifier contains unsafe or invalid characters.")
    if _contains_forbidden_command(parameters):
        raise ValueError("Action parameters contain forbidden command or script patterns.")
    definition = ACTION_CATALOG[cleaned_type]
    try:
        validated = definition.params_model.model_validate(parameters)
    except ValidationError as exc:
        raise ValueError(f"Invalid parameters for '{cleaned_type}': {exc}") from exc
    return definition, validated.model_dump(mode="json")


__all__ = [
    "ACTION_CATALOG",
    "ACTION_CATALOG_VERSION",
    "ActionDefinition",
    "RestartServiceParams",
    "RollbackDeploymentParams",
    "compute_canonical_params_hash",
    "validate_allowlisted_action",
]
