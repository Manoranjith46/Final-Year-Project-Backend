"""Restricted, authorization-bound remediation executor registry and interfaces."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from ev_masre_core.safety.action_catalog import ACTION_CATALOG, validate_allowlisted_action


class ExecutionStatus(StrEnum):
    """Normalized outcome states for external remediation invocations."""

    REJECTED = "rejected"
    ACCEPTED = "accepted"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True)
class AuthorizedExecutionContext:
    """Immutable, authorization-bound context handed to an approved executor."""

    remediation_id: UUID
    attempt_number: int
    workspace_id: UUID
    incident_id: UUID
    approval_request_id: UUID
    approver_id: UUID
    policy_id: UUID
    policy_version: int
    integration_id: UUID | None
    action_type: str
    provider_type: str
    target_service: str
    parameters: dict[str, Any]
    params_hash: str
    idempotency_key: str
    correlation_id: str
    deadline_seconds: float = 30.0
    authorized_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """Normalized result returned by an action executor adapter."""

    status: ExecutionStatus
    external_operation_id: str | None = None
    message: str = ""
    raw_outcome: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    retryable_before_dispatch: bool = False


@runtime_checkable
class ActionExecutorProtocol(Protocol):
    """Provider-specific adapter interface for one allowlisted action type."""

    action_type: str
    provider_type: str

    async def execute(self, ctx: AuthorizedExecutionContext) -> ExecutionResult:
        """Invoke the restricted external operation with bounded deadline."""

    async def get_operation_status(self, *, external_operation_id: str) -> ExecutionResult:
        """Reconcile actual external operation status without repeating mutation."""


class ExecutorRegistry:
    """Strict allowlist mapping ``(action_type, provider_type)`` to executors.

    Never executes arbitrary commands, scripts, or unregistered providers.
    Contains NO default fake-success executors.
    """

    def __init__(self) -> None:
        """Initialize an empty executor registry."""
        self._executors: dict[tuple[str, str], ActionExecutorProtocol] = {}

    def register(self, executor: ActionExecutorProtocol) -> None:
        """Register an executor strictly for an allowlisted action type."""
        if executor.action_type not in ACTION_CATALOG:
            raise ValueError(
                f"Cannot register executor for non-allowlisted action '{executor.action_type}'."
            )
        key = (executor.action_type, executor.provider_type)
        if key in self._executors:
            raise ValueError(f"Executor already registered for {key}.")
        self._executors[key] = executor

    def resolve(self, *, action_type: str, provider_type: str) -> ActionExecutorProtocol | None:
        """Look up a registered executor without falling back to generic execution."""
        return self._executors.get((action_type, provider_type))

    def registered_keys(self) -> tuple[tuple[str, str], ...]:
        """Return sorted list of registered ``(action_type, provider_type)`` pairs."""
        return tuple(sorted(self._executors.keys()))


def validate_execution_request(
    *,
    action_type: str,
    target_service: str,
    parameters: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Re-validate action allowlist and strict parameter schema before execution."""
    definition, validated_params = validate_allowlisted_action(
        action_type=action_type,
        target_service=target_service,
        parameters=parameters,
    )
    return definition.provider_type, validated_params


__all__ = [
    "ActionExecutorProtocol",
    "AuthorizedExecutionContext",
    "ExecutionResult",
    "ExecutionStatus",
    "ExecutorRegistry",
    "validate_execution_request",
]
