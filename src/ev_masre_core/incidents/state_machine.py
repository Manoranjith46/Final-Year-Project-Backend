"""Validated incident lifecycle state machine (prevents generic PATCH bypass)."""

from __future__ import annotations

from ev_masre_core.persistence.enums import IncidentStatus
from ev_masre_core.shared.errors import ConflictError

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    IncidentStatus.OPEN.value: frozenset(
        {
            IncidentStatus.INVESTIGATING.value,
            IncidentStatus.MONITORING.value,
            IncidentStatus.NEEDS_ATTENTION.value,
            IncidentStatus.RESOLVED.value,
        }
    ),
    IncidentStatus.INVESTIGATING.value: frozenset(
        {
            IncidentStatus.AWAITING_APPROVAL.value,
            IncidentStatus.MONITORING.value,
            IncidentStatus.NEEDS_ATTENTION.value,
            IncidentStatus.RESOLVED.value,
        }
    ),
    IncidentStatus.AWAITING_APPROVAL.value: frozenset(
        {
            IncidentStatus.REMEDIATING.value,
            IncidentStatus.NEEDS_ATTENTION.value,
            IncidentStatus.RESOLVED.value,
        }
    ),
    IncidentStatus.REMEDIATING.value: frozenset(
        {
            IncidentStatus.VERIFYING_RECOVERY.value,
            IncidentStatus.NEEDS_ATTENTION.value,
        }
    ),
    IncidentStatus.VERIFYING_RECOVERY.value: frozenset(
        {
            IncidentStatus.RESOLVED.value,
            IncidentStatus.NEEDS_ATTENTION.value,
        }
    ),
    IncidentStatus.MONITORING.value: frozenset(
        {
            IncidentStatus.INVESTIGATING.value,
            IncidentStatus.NEEDS_ATTENTION.value,
            IncidentStatus.RESOLVED.value,
        }
    ),
    IncidentStatus.NEEDS_ATTENTION.value: frozenset(
        {
            IncidentStatus.INVESTIGATING.value,
            IncidentStatus.MONITORING.value,
            IncidentStatus.RESOLVED.value,
        }
    ),
    IncidentStatus.RESOLVED.value: frozenset(
        {
            IncidentStatus.OPEN.value,
        }
    ),
}


def validate_transition(current_status: str, target_status: str) -> None:
    """Validate an incident state transition or raise ``409 Conflict``."""
    allowed = _ALLOWED_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise ConflictError(
            f"Invalid incident transition from '{current_status}' to '{target_status}'.",
            code="invalid_incident_transition",
        )
