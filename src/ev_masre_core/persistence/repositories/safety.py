"""Restricted-mutation repositories for policies, approvals, remediations, and recovery."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.models.safety import (
    ApprovalDecision,
    ApprovalRequest,
    Policy,
    PolicyDecision,
    RecoveryCheck,
    RemediationAction,
)
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class PolicyRepository:
    """Workspace-scoped persistence for policies and append-only policy decisions."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add_policy(self, policy: Policy) -> Policy:
        """Persist a versioned policy."""
        self._session.add(policy)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="policy") from exc
        return policy

    async def append_decision(self, decision: PolicyDecision) -> PolicyDecision:
        """Append an immutable policy decision (no update/delete exposed)."""
        self._session.add(decision)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="policy_decision") from exc
        return decision


class ApprovalRepository:
    """Workspace-scoped persistence for approval requests and append-only decisions."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add_request(self, request_row: ApprovalRequest) -> ApprovalRequest:
        """Persist a pending approval request."""
        self._session.add(request_row)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="approval_request") from exc
        return request_row

    async def get_request(
        self,
        *,
        workspace_id: UUID,
        approval_request_id: UUID,
    ) -> ApprovalRequest | None:
        """Fetch an approval request scoped to ``workspace_id``."""
        stmt = select(ApprovalRequest).where(
            ApprovalRequest.workspace_id == workspace_id,
            ApprovalRequest.id == approval_request_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def append_decision(self, decision: ApprovalDecision) -> ApprovalDecision:
        """Append an immutable human approval decision (no update/delete exposed)."""
        self._session.add(decision)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="approval_decision") from exc
        return decision


class RemediationRepository:
    """Workspace-scoped persistence for remediation actions and recovery checks."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add_action(self, action: RemediationAction) -> RemediationAction:
        """Persist a proposed remediation action."""
        self._session.add(action)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="remediation_action") from exc
        return action

    async def get_action(
        self,
        *,
        workspace_id: UUID,
        remediation_action_id: UUID,
    ) -> RemediationAction | None:
        """Fetch a remediation action scoped to ``workspace_id``."""
        stmt = select(RemediationAction).where(
            RemediationAction.workspace_id == workspace_id,
            RemediationAction.id == remediation_action_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def append_recovery_check(self, check: RecoveryCheck) -> RecoveryCheck:
        """Append an immutable recovery verification check (no update/delete exposed)."""
        self._session.add(check)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="recovery_check") from exc
        return check

    async def list_recovery_checks(
        self,
        *,
        workspace_id: UUID,
        remediation_action_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[RecoveryCheck]:
        """List recovery checks for a scoped remediation action."""
        page = pagination or PaginationParams()
        stmt = (
            select(RecoveryCheck)
            .where(
                RecoveryCheck.workspace_id == workspace_id,
                RecoveryCheck.remediation_action_id == remediation_action_id,
            )
            .order_by(RecoveryCheck.checked_at.desc(), RecoveryCheck.id.desc())
            .limit(page.limit + 1)
            .offset(page.offset)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return Page(
            items=rows[: page.limit],
            limit=page.limit,
            offset=page.offset,
            has_more=len(rows) > page.limit,
        )
