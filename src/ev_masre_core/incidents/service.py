"""Incident Manager service: dedup, lifecycle, timeline, and atomic outbox handoff."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from ev_masre_core.incidents.deduplication import compute_dedup_key
from ev_masre_core.incidents.state_machine import validate_transition
from ev_masre_core.observability.logging import scrub_secrets
from ev_masre_core.persistence.enums import (
    AuditOutcome,
    IncidentStatus,
    OutboxStatus,
)
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.incidents import Incident, IncidentEvent
from ev_masre_core.persistence.models.workflow import AuditEvent, OutboxEvent
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.context import get_correlation_id, get_request_id
from ev_masre_core.shared.errors import NotFoundError


def _inc_audit(
    *,
    workspace_id: UUID,
    actor_id: UUID | None,
    action: str,
    incident_id: UUID,
    correlation_id: str,
) -> AuditEvent:
    return AuditEvent(
        workspace_id=workspace_id,
        actor_type="user" if actor_id else "system",
        actor_id=actor_id,
        action=action,
        resource_type="incident",
        resource_id=incident_id,
        request_id=get_request_id(),
        correlation_id=correlation_id,
        outcome=AuditOutcome.SUCCESS.value,
        event_metadata={},
        occurred_at=datetime.now(tz=UTC),
    )


class IncidentService:
    """Coordinates incident creation, deduplication, transitions, and outbox intent."""

    async def create_or_correlate(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        project_id: UUID,
        actor_id: UUID | None,
        title: str,
        symptom_summary: str,
        severity: str,
        service_names: list[str],
        source: str,
        source_integration_id: UUID | None = None,
        fingerprint: str | None = None,
        detected_at: datetime | None = None,
    ) -> tuple[Incident, bool]:
        """Create an incident + timeline + pending outbox event atomically, or correlate duplicate.

        Returns:
            Tuple of ``(incident, is_duplicate)``. Does NOT publish to Redis Streams.
        """
        project = await uow.projects.get_by_id(workspace_id=workspace_id, project_id=project_id)
        if project is None:
            raise NotFoundError("Project not found.", details={"entity": "project"})

        now = detected_at or datetime.now(tz=UTC)
        corr_id = get_correlation_id() or get_request_id() or uuid4().hex
        dedup_key: str | None = None
        if fingerprint:
            dedup_key = compute_dedup_key(
                workspace_id=workspace_id,
                project_id=project_id,
                service_name=service_names[0],
                source_integration_id=source_integration_id,
                fingerprint=fingerprint,
            )
            existing = await uow.incidents.get_active_by_dedup_key(
                workspace_id=workspace_id,
                project_id=project_id,
                dedup_key=dedup_key,
            )
            if existing is not None:
                await uow.incidents.append_event(
                    IncidentEvent(
                        workspace_id=workspace_id,
                        incident_id=existing.id,
                        event_type="incident.duplicate_correlated",
                        actor_type="user" if actor_id else "system",
                        actor_id=actor_id,
                        payload={"source": source, "summary": scrub_secrets(symptom_summary[:500])},
                        occurred_at=now,
                    )
                )
                await uow.commit()
                return existing, True

        incident = Incident(
            id=uuid4(),
            workspace_id=workspace_id,
            project_id=project_id,
            source_integration_id=source_integration_id,
            title=scrub_secrets(title.strip()),
            symptom_summary=scrub_secrets(symptom_summary.strip()),
            severity=severity,
            status=IncidentStatus.OPEN.value,
            service_names=service_names,
            dedup_key=dedup_key,
            source=source,
            correlation_id=corr_id,
            detected_at=now,
        )
        await uow.incidents.add(incident)
        await uow.incidents.append_event(
            IncidentEvent(
                workspace_id=workspace_id,
                incident_id=incident.id,
                event_type="incident.created",
                actor_type="user" if actor_id else "system",
                actor_id=actor_id,
                payload={"severity": severity, "source": source},
                occurred_at=now,
            )
        )
        # Durable pending handoff intent for Phase 7 workers (NOT published in Phase 6).
        await uow.outbox.add(
            OutboxEvent(
                workspace_id=workspace_id,
                stream_name="stream:investigations",
                event_type="incident.created",
                schema_version="1.0",
                aggregate_type="incident",
                aggregate_id=incident.id,
                payload={
                    "incident_id": str(incident.id),
                    "workspace_id": str(workspace_id),
                    "project_id": str(project_id),
                    "service_names": service_names,
                },
                request_id=get_request_id(),
                correlation_id=corr_id,
                status=OutboxStatus.PENDING.value,
                available_at=now,
            )
        )
        await uow.audit.append(
            _inc_audit(
                workspace_id=workspace_id,
                actor_id=actor_id,
                action="incident.create",
                incident_id=incident.id,
                correlation_id=corr_id,
            )
        )
        await uow.commit()
        return incident, False

    async def update_metadata(
        self,
        uow: UnitOfWork,
        *,
        incident: Incident,
        actor: User,
        title: str | None,
        symptom_summary: str | None,
        severity: str | None,
    ) -> Incident:
        """Update non-lifecycle metadata without bypassing state transitions."""
        if title is not None:
            incident.title = scrub_secrets(title.strip())
        if symptom_summary is not None:
            incident.symptom_summary = scrub_secrets(symptom_summary.strip())
        if severity is not None:
            incident.severity = severity
        now = datetime.now(tz=UTC)
        await uow.incidents.append_event(
            IncidentEvent(
                workspace_id=incident.workspace_id,
                incident_id=incident.id,
                event_type="incident.updated",
                actor_type="user",
                actor_id=actor.id,
                payload={},
                occurred_at=now,
            )
        )
        await uow.audit.append(
            _inc_audit(
                workspace_id=incident.workspace_id,
                actor_id=actor.id,
                action="incident.update",
                incident_id=incident.id,
                correlation_id=incident.correlation_id,
            )
        )
        await uow.commit()
        return incident

    async def acknowledge(
        self,
        uow: UnitOfWork,
        *,
        incident: Incident,
        actor: User,
        reason: str,
    ) -> Incident:
        """Acknowledge an open incident and transition to ``monitoring``."""
        validate_transition(incident.status, IncidentStatus.MONITORING.value)
        incident.status = IncidentStatus.MONITORING.value
        await uow.incidents.append_event(
            IncidentEvent(
                workspace_id=incident.workspace_id,
                incident_id=incident.id,
                event_type="incident.acknowledged",
                actor_type="user",
                actor_id=actor.id,
                payload={"reason": scrub_secrets(reason)},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        await uow.audit.append(
            _inc_audit(
                workspace_id=incident.workspace_id,
                actor_id=actor.id,
                action="incident.acknowledge",
                incident_id=incident.id,
                correlation_id=incident.correlation_id,
            )
        )
        await uow.commit()
        return incident

    async def close_manually(
        self,
        uow: UnitOfWork,
        *,
        incident: Incident,
        actor: User,
        reason: str,
    ) -> Incident:
        """Administrative manual closure (distinct from verified Phase 10 recovery)."""
        validate_transition(incident.status, IncidentStatus.RESOLVED.value)
        now = datetime.now(tz=UTC)
        incident.status = IncidentStatus.RESOLVED.value
        incident.resolved_at = now
        await uow.incidents.append_event(
            IncidentEvent(
                workspace_id=incident.workspace_id,
                incident_id=incident.id,
                event_type="incident.manually_closed",
                actor_type="user",
                actor_id=actor.id,
                payload={"reason": scrub_secrets(reason), "recovery_verified": False},
                occurred_at=now,
            )
        )
        await uow.audit.append(
            _inc_audit(
                workspace_id=incident.workspace_id,
                actor_id=actor.id,
                action="incident.close",
                incident_id=incident.id,
                correlation_id=incident.correlation_id,
            )
        )
        await uow.commit()
        return incident

    async def reopen(
        self,
        uow: UnitOfWork,
        *,
        incident: Incident,
        actor: User,
        reason: str,
    ) -> Incident:
        """Reopen a previously resolved incident."""
        validate_transition(incident.status, IncidentStatus.OPEN.value)
        incident.status = IncidentStatus.OPEN.value
        incident.resolved_at = None
        await uow.incidents.append_event(
            IncidentEvent(
                workspace_id=incident.workspace_id,
                incident_id=incident.id,
                event_type="incident.reopened",
                actor_type="user",
                actor_id=actor.id,
                payload={"reason": scrub_secrets(reason)},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        await uow.audit.append(
            _inc_audit(
                workspace_id=incident.workspace_id,
                actor_id=actor.id,
                action="incident.reopen",
                incident_id=incident.id,
                correlation_id=incident.correlation_id,
            )
        )
        await uow.commit()
        return incident
