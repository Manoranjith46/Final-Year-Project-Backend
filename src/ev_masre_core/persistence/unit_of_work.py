"""Explicit Unit of Work managing atomic multi-repository transactions."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.repositories import (
    ApprovalRepository,
    AuditRepository,
    EvidenceRepository,
    IdempotencyRepository,
    IncidentRepository,
    IntegrationCredentialRepository,
    IntegrationRepository,
    InvestigationRepository,
    JobRepository,
    OutboxRepository,
    PasswordResetRepository,
    PolicyRepository,
    ProjectRepository,
    RemediationRepository,
    ReportRepository,
    RoleRepository,
    SessionRepository,
    UserRepository,
    WatchRepository,
    WorkspaceMemberRepository,
    WorkspaceRepository,
)


class UnitOfWork:
    """Groups repositories around a single explicit :class:`AsyncSession` transaction."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind all domain repositories to ``session``."""
        self.session = session
        self.users = UserRepository(session)
        self.roles = RoleRepository(session)
        self.sessions = SessionRepository(session)
        self.password_resets = PasswordResetRepository(session)
        self.workspaces = WorkspaceRepository(session)
        self.workspace_members = WorkspaceMemberRepository(session)
        self.projects = ProjectRepository(session)
        self.incidents = IncidentRepository(session)
        self.integrations = IntegrationRepository(session)
        self.integration_credentials = IntegrationCredentialRepository(session)
        self.watches = WatchRepository(session)
        self.evidence = EvidenceRepository(session)
        self.investigations = InvestigationRepository(session)
        self.policies = PolicyRepository(session)
        self.approvals = ApprovalRepository(session)
        self.remediations = RemediationRepository(session)
        self.audit = AuditRepository(session)
        self.outbox = OutboxRepository(session)
        self.jobs = JobRepository(session)
        self.idempotency = IdempotencyRepository(session)
        self.reports = ReportRepository(session)

    async def commit(self) -> None:
        """Commit the current transaction explicitly."""
        await self.session.commit()

    async def rollback(self) -> None:
        """Roll back all pending changes in the current transaction."""
        await self.session.rollback()

    async def __aenter__(self) -> UnitOfWork:
        """Enter async context manager."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        """Roll back automatically if an exception exits the block."""
        if exc_type is not None:
            await self.rollback()
