"""Workspace and membership management service with ownership safeguards."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from ev_masre_core.auth.rbac import ROLE_PERMISSIONS, can_assign_role
from ev_masre_core.persistence.enums import AuditOutcome, MembershipStatus, WorkspaceStatus
from ev_masre_core.persistence.models.identity import Role, User, Workspace, WorkspaceMember
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.repositories.base import Page, PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.context import get_correlation_id, get_request_id
from ev_masre_core.shared.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationAppError,
)


def _ws_audit(
    *,
    workspace_id: UUID,
    actor_id: UUID,
    action: str,
    resource_type: str = "workspace",
    resource_id: UUID | None = None,
    metadata: dict[str, object] | None = None,
) -> AuditEvent:
    req_id = get_request_id()
    return AuditEvent(
        workspace_id=workspace_id,
        actor_type="user",
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id or workspace_id,
        request_id=req_id,
        correlation_id=get_correlation_id() or req_id or uuid4().hex,
        outcome=AuditOutcome.SUCCESS.value,
        event_metadata=metadata or {},
        occurred_at=datetime.now(tz=UTC),
    )


class WorkspaceService:
    """Manages workspace lifecycle, membership, roles, and audit events."""

    async def create_workspace(
        self,
        uow: UnitOfWork,
        *,
        creator: User,
        slug: str,
        name: str,
    ) -> Workspace:
        """Create a workspace and assign creator the ``admin`` role atomically."""
        admin_role = await uow.roles.get_by_name("admin")
        if admin_role is None:
            admin_role = await uow.roles.add(
                Role(name="admin", description="Workspace administrator", is_system=True)
            )
        ws = Workspace(
            slug=slug.strip().lower(),
            name=name.strip(),
            status=WorkspaceStatus.ACTIVE.value,
            created_by=creator.id,
        )
        await uow.workspaces.add(ws)
        member = WorkspaceMember(
            workspace_id=ws.id,
            user_id=creator.id,
            role_id=admin_role.id,
            status=MembershipStatus.ACTIVE.value,
            joined_at=datetime.now(tz=UTC),
        )
        await uow.workspace_members.add(member)
        await uow.audit.append(
            _ws_audit(workspace_id=ws.id, actor_id=creator.id, action="workspace.create")
        )
        await uow.commit()
        return ws

    async def update_workspace(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        actor: User,
        name: str | None,
    ) -> Workspace:
        """Update non-immutable workspace metadata."""
        ws = await uow.workspaces.get_by_id(workspace_id)
        if ws is None or ws.status == WorkspaceStatus.ARCHIVED.value:
            raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
        if name is not None:
            ws.name = name.strip()
        await uow.audit.append(
            _ws_audit(workspace_id=ws.id, actor_id=actor.id, action="workspace.update")
        )
        await uow.commit()
        return ws

    async def archive_workspace(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        actor: User,
    ) -> None:
        """Archive (soft-delete) a workspace to preserve operational & audit history."""
        ws = await uow.workspaces.get_by_id(workspace_id)
        if ws is None or ws.status == WorkspaceStatus.ARCHIVED.value:
            raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
        ws.status = WorkspaceStatus.ARCHIVED.value
        await uow.audit.append(
            _ws_audit(workspace_id=ws.id, actor_id=actor.id, action="workspace.archive")
        )
        await uow.commit()

    async def add_member(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        actor: User,
        actor_role: str,
        target_email: str,
        target_role_name: str,
    ) -> tuple[WorkspaceMember, User, Role]:
        """Add an existing user to a workspace within actor's delegated authority."""
        role_key = target_role_name.strip().lower()
        if role_key not in ROLE_PERMISSIONS:
            raise ValidationAppError("Unknown role name.", code="invalid_role")
        if not can_assign_role(actor_role=actor_role, target_role=role_key):
            raise ForbiddenError(
                "Cannot assign a role exceeding your authority.",
                code="role_escalation_denied",
            )
        target_user = await uow.users.get_by_email(target_email.strip().lower())
        if target_user is None or not target_user.is_active:
            raise NotFoundError("Target user not found.", details={"entity": "user"})
        role = await uow.roles.get_by_name(role_key)
        if role is None:
            role = await uow.roles.add(
                Role(name=role_key, description=f"{role_key} role", is_system=True)
            )
        member = WorkspaceMember(
            workspace_id=workspace_id,
            user_id=target_user.id,
            role_id=role.id,
            status=MembershipStatus.ACTIVE.value,
            joined_at=datetime.now(tz=UTC),
        )
        await uow.workspace_members.add(member)
        await uow.audit.append(
            _ws_audit(
                workspace_id=workspace_id,
                actor_id=actor.id,
                action="workspace.member.add",
                resource_type="workspace_member",
                resource_id=member.id,
                metadata={"target_user_id": str(target_user.id), "role": role.name},
            )
        )
        await uow.commit()
        return member, target_user, role

    async def list_members(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        pagination: PaginationParams,
    ) -> Page[tuple[WorkspaceMember, User, Role]]:
        """List non-removed workspace members with pagination."""
        return await uow.workspace_members.list_by_workspace(
            workspace_id=workspace_id,
            pagination=pagination,
        )

    async def update_member_role(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        member_id: UUID,
        actor: User,
        actor_role: str,
        new_role_name: str,
    ) -> tuple[WorkspaceMember, User, Role]:
        """Update a member's role while preventing escalation or removing final admin."""
        role_key = new_role_name.strip().lower()
        if role_key not in ROLE_PERMISSIONS:
            raise ValidationAppError("Unknown role name.", code="invalid_role")
        if not can_assign_role(actor_role=actor_role, target_role=role_key):
            raise ForbiddenError(
                "Cannot assign a role exceeding your authority.",
                code="role_escalation_denied",
            )
        member = await uow.workspace_members.get_by_id(
            workspace_id=workspace_id,
            member_id=member_id,
        )
        if member is None or member.status == MembershipStatus.REMOVED.value:
            raise NotFoundError("Member not found.", details={"entity": "workspace_member"})

        current_role = await uow.roles.get_by_id(member.role_id)
        if current_role is not None and current_role.name == "admin" and role_key != "admin":
            admin_count = await uow.workspace_members.count_active_by_role(
                workspace_id=workspace_id,
                role_name="admin",
            )
            if admin_count <= 1:
                raise ConflictError(
                    "Cannot demote the final workspace admin.",
                    code="last_admin_protected",
                )

        new_role = await uow.roles.get_by_name(role_key)
        if new_role is None:
            new_role = await uow.roles.add(
                Role(name=role_key, description=f"{role_key} role", is_system=True)
            )
        member.role_id = new_role.id
        target_user = await uow.users.get_by_id(member.user_id)
        if target_user is None:
            raise NotFoundError("Member user not found.", details={"entity": "user"})
        await uow.audit.append(
            _ws_audit(
                workspace_id=workspace_id,
                actor_id=actor.id,
                action="workspace.member.role_update",
                resource_type="workspace_member",
                resource_id=member.id,
                metadata={"role": new_role.name},
            )
        )
        await uow.commit()
        return member, target_user, new_role

    async def remove_member(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: UUID,
        member_id: UUID,
        actor: User,
    ) -> None:
        """Mark a member removed while protecting the final workspace admin."""
        member = await uow.workspace_members.get_by_id(
            workspace_id=workspace_id,
            member_id=member_id,
        )
        if member is None or member.status == MembershipStatus.REMOVED.value:
            raise NotFoundError("Member not found.", details={"entity": "workspace_member"})
        current_role = await uow.roles.get_by_id(member.role_id)
        if current_role is not None and current_role.name == "admin":
            admin_count = await uow.workspace_members.count_active_by_role(
                workspace_id=workspace_id,
                role_name="admin",
            )
            if admin_count <= 1:
                raise ConflictError(
                    "Cannot remove the final workspace admin.",
                    code="last_admin_protected",
                )
        member.status = MembershipStatus.REMOVED.value
        await uow.audit.append(
            _ws_audit(
                workspace_id=workspace_id,
                actor_id=actor.id,
                action="workspace.member.remove",
                resource_type="workspace_member",
                resource_id=member.id,
            )
        )
        await uow.commit()
