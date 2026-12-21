"""Workspace-scoped project management service."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from ev_masre_core.persistence.enums import AuditOutcome
from ev_masre_core.persistence.models.identity import Project, User
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.context import get_correlation_id, get_request_id


def _proj_audit(
    *,
    workspace_id: UUID,
    actor_id: UUID,
    action: str,
    project_id: UUID,
) -> AuditEvent:
    req_id = get_request_id()
    return AuditEvent(
        workspace_id=workspace_id,
        actor_type="user",
        actor_id=actor_id,
        action=action,
        resource_type="project",
        resource_id=project_id,
        request_id=req_id,
        correlation_id=get_correlation_id() or req_id or uuid4().hex,
        outcome=AuditOutcome.SUCCESS.value,
        event_metadata={},
        occurred_at=datetime.now(tz=UTC),
    )


class ProjectService:
    """Manages project CRUD strictly inside its owning workspace."""

    async def create_project(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        actor: User,
        slug: str,
        name: str,
        environment: str,
        default_config: dict[str, Any],
    ) -> Project:
        """Create a project inside ``workspace_id`` and persist audit event."""
        project = Project(
            workspace_id=workspace_id,
            slug=slug.strip().lower(),
            name=name.strip(),
            environment=environment.strip(),
            default_config=default_config,
        )
        await uow.projects.add(project)
        await uow.audit.append(
            _proj_audit(
                workspace_id=workspace_id,
                actor_id=actor.id,
                action="project.create",
                project_id=project.id,
            )
        )
        await uow.commit()
        return project

    async def update_project(
        self,
        uow: UnitOfWork,
        *,
        project: Project,
        actor: User,
        name: str | None,
        environment: str | None,
        default_config: dict[str, Any] | None,
    ) -> Project:
        """Update mutable project metadata (workspace_id is immutable)."""
        if name is not None:
            project.name = name.strip()
        if environment is not None:
            project.environment = environment.strip()
        if default_config is not None:
            project.default_config = default_config
        await uow.audit.append(
            _proj_audit(
                workspace_id=project.workspace_id,
                actor_id=actor.id,
                action="project.update",
                project_id=project.id,
            )
        )
        await uow.commit()
        return project

    async def archive_project(
        self,
        uow: UnitOfWork,
        *,
        project: Project,
        actor: User,
    ) -> None:
        """Archive project metadata without cascading deletion of operational history."""
        cfg = dict(project.default_config or {})
        cfg["archived"] = True
        cfg["archived_at"] = datetime.now(tz=UTC).isoformat()
        project.default_config = cfg
        await uow.audit.append(
            _proj_audit(
                workspace_id=project.workspace_id,
                actor_id=actor.id,
                action="project.archive",
                project_id=project.id,
            )
        )
        await uow.commit()
