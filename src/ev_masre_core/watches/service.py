"""Watch Manager service (CRUD, idempotent start/stop intent, checkpoints, audit)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from ev_masre_core.integrations.permissions import (
    ReadPermission,
    check_read_permission,
    validate_service_in_scope,
)
from ev_masre_core.persistence.enums import AuditOutcome, WatchStatus
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.integrations import (
    WatchCheckpoint,
    WatchEvent,
    WatchSession,
)
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.context import get_correlation_id, get_request_id
from ev_masre_core.shared.errors import NotFoundError, ValidationAppError


def _watch_audit(
    *,
    workspace_id: UUID,
    actor_id: UUID,
    action: str,
    watch_id: UUID,
) -> AuditEvent:
    req_id = get_request_id()
    return AuditEvent(
        workspace_id=workspace_id,
        actor_type="user",
        actor_id=actor_id,
        action=action,
        resource_type="watch_session",
        resource_id=watch_id,
        request_id=req_id,
        correlation_id=get_correlation_id() or req_id or uuid4().hex,
        outcome=AuditOutcome.SUCCESS.value,
        event_metadata={},
        occurred_at=datetime.now(tz=UTC),
    )


class WatchManager:
    """Manages watch configuration and requested start/stop state cleanly.

    Does NOT spawn in-process polling loops; Phase 7 workers execute watches.
    """

    async def create_watch(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        workspace_id: UUID,
        project_id: UUID,
        integration_id: UUID,
        service_name: str,
        poll_interval_sec: int,
        query_config: dict[str, Any],
    ) -> WatchSession:
        """Create a paused watch after validating project, integration, perm & scope."""
        project = await uow.projects.get_by_id(workspace_id=workspace_id, project_id=project_id)
        if project is None:
            raise NotFoundError("Project not found.", details={"entity": "project"})

        integration = await uow.integrations.get_by_id(
            workspace_id=workspace_id,
            integration_id=integration_id,
        )
        if integration is None or not integration.is_enabled:
            raise ValidationAppError("Referenced integration is unavailable or disabled.")

        if integration.provider_type == "prometheus":
            check_read_permission(integration.permissions_scope, ReadPermission.METRICS_READ)
        elif integration.provider_type == "loki":
            check_read_permission(integration.permissions_scope, ReadPermission.LOGS_READ)
        else:
            raise ValidationAppError(
                f"Provider '{integration.provider_type}' is not supported for watches."
            )
        validate_service_in_scope(integration.scoped_resources, service_name)

        now = datetime.now(tz=UTC)
        watch = WatchSession(
            id=uuid4(),
            workspace_id=workspace_id,
            project_id=project_id,
            integration_id=integration_id,
            service_name=service_name.strip(),
            status=WatchStatus.PAUSED.value,
            poll_interval_sec=poll_interval_sec,
            query_config=query_config,
        )
        await uow.watches.add(watch)
        await uow.watches.add_checkpoint(
            WatchCheckpoint(
                workspace_id=workspace_id,
                watch_session_id=watch.id,
                consecutive_failures=0,
            )
        )
        await uow.watches.append_event(
            WatchEvent(
                workspace_id=workspace_id,
                watch_session_id=watch.id,
                event_type="watch.created",
                payload={"service_name": watch.service_name},
                occurred_at=now,
            )
        )
        await uow.audit.append(
            _watch_audit(
                workspace_id=workspace_id,
                actor_id=actor.id,
                action="watch.create",
                watch_id=watch.id,
            )
        )
        await uow.commit()
        return watch

    async def update_watch(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        watch: WatchSession,
        poll_interval_sec: int | None,
        query_config: dict[str, Any] | None,
    ) -> WatchSession:
        """Update mutable watch parameters."""
        if poll_interval_sec is not None:
            watch.poll_interval_sec = poll_interval_sec
        if query_config is not None:
            watch.query_config = query_config
        await uow.audit.append(
            _watch_audit(
                workspace_id=watch.workspace_id,
                actor_id=actor.id,
                action="watch.update",
                watch_id=watch.id,
            )
        )
        await uow.commit()
        return watch

    async def request_start(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        watch: WatchSession,
    ) -> WatchSession:
        """Idempotently record start intent (Phase 7 workers begin active polling)."""
        now = datetime.now(tz=UTC)
        if watch.status == WatchStatus.ACTIVE.value:
            return watch
        watch.status = WatchStatus.ACTIVE.value
        await uow.watches.append_event(
            WatchEvent(
                workspace_id=watch.workspace_id,
                watch_session_id=watch.id,
                event_type="watch.start_requested",
                payload={"worker_execution_state": "not_started_phase6"},
                occurred_at=now,
            )
        )
        await uow.audit.append(
            _watch_audit(
                workspace_id=watch.workspace_id,
                actor_id=actor.id,
                action="watch.start_requested",
                watch_id=watch.id,
            )
        )
        await uow.commit()
        return watch

    async def request_stop(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        watch: WatchSession,
    ) -> WatchSession:
        """Idempotently record stop intent."""
        now = datetime.now(tz=UTC)
        if watch.status == WatchStatus.STOPPED.value:
            return watch
        watch.status = WatchStatus.STOPPED.value
        await uow.watches.append_event(
            WatchEvent(
                workspace_id=watch.workspace_id,
                watch_session_id=watch.id,
                event_type="watch.stop_requested",
                payload={},
                occurred_at=now,
            )
        )
        await uow.audit.append(
            _watch_audit(
                workspace_id=watch.workspace_id,
                actor_id=actor.id,
                action="watch.stop_requested",
                watch_id=watch.id,
            )
        )
        await uow.commit()
        return watch
