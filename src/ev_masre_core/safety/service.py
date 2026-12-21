"""Application services for versioned policies, action proposals, and human approvals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.enums import (
    ApprovalDecisionValue,
    ApprovalStatus,
    AuditOutcome,
    PolicyDecisionOutcome,
    PolicyDecisionPhase,
    RemediationStatus,
)
from ev_masre_core.persistence.models.safety import (
    ApprovalDecision,
    ApprovalRequest,
    Policy,
    PolicyDecision,
    RemediationAction,
)
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.repositories.safety import ApprovalRepository, PolicyRepository
from ev_masre_core.persistence.repositories.workflow import AuditRepository
from ev_masre_core.safety.action_catalog import (
    compute_canonical_params_hash,
    validate_allowlisted_action,
)
from ev_masre_core.safety.policy_engine import (
    PolicyEvaluationInput,
    PolicyEvaluationResult,
    PolicyRules,
    PolicySnapshot,
    evaluate_policy,
)
from ev_masre_core.shared.errors import ConflictError, ForbiddenError, NotFoundError


@dataclass(slots=True)
class SafetyMetricsSnapshot:
    """Actual low-cardinality policy & approval counters (no execution rates)."""

    evaluations: int = 0
    denied_count: int = 0
    pending_approvals: int = 0
    approved_count: int = 0
    rejected_count: int = 0
    expired_count: int = 0


def _to_snapshot(pol: Policy) -> PolicySnapshot:
    return PolicySnapshot(
        policy_id=pol.id,
        version=pol.version,
        is_active=pol.is_active,
        allowed_action_types=frozenset(pol.allowed_action_types or ()),
        rules=PolicyRules.model_validate(pol.rules or {}),
        required_approvals=pol.required_approvals,
        approval_ttl_sec=pol.approval_ttl_sec,
    )


class PolicyService:
    """Manages versioned, archive-preserving policies and deterministic evaluations."""

    async def create_policy(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        actor_id: UUID,
        name: str,
        allowed_action_types: list[str],
        rules: PolicyRules,
        required_approvals: int = 1,
        approval_ttl_sec: int = 900,
        correlation_id: str = "",
    ) -> Policy:
        """Create a new policy version while enforcing mandatory human approval."""
        if not rules.require_human_approval:
            raise ConflictError(
                "Policies cannot disable mandatory human approval.",
                code="safety_invariant_violation",
            )
        now = datetime.now(tz=UTC)
        pol = Policy(
            workspace_id=workspace_id,
            name=name.strip(),
            version=1,
            is_active=True,
            allowed_action_types=list(allowed_action_types),
            rules=rules.model_dump(mode="json"),
            required_approvals=max(1, required_approvals),
            approval_ttl_sec=max(60, approval_ttl_sec),
        )
        await PolicyRepository(session).add_policy(pol)
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="policy.created",
                resource_type="policy",
                resource_id=pol.id,
                correlation_id=correlation_id or str(pol.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"version": pol.version, "name": pol.name},
                occurred_at=now,
            )
        )
        return pol

    async def get_policy(
        self, session: AsyncSession, *, workspace_id: UUID, policy_id: UUID
    ) -> Policy:
        """Fetch a policy strictly scoped to ``workspace_id``."""
        stmt = select(Policy).where(Policy.workspace_id == workspace_id, Policy.id == policy_id)
        pol = (await session.execute(stmt)).scalar_one_or_none()
        if pol is None:
            raise NotFoundError("Policy not found.", code="policy_not_found")
        return pol

    async def list_policies(
        self, session: AsyncSession, *, workspace_id: UUID, active_only: bool = False
    ) -> list[Policy]:
        """List policies scoped to ``workspace_id``."""
        stmt = select(Policy).where(Policy.workspace_id == workspace_id)
        if active_only:
            stmt = stmt.where(Policy.is_active.is_(True))
        stmt = stmt.order_by(Policy.created_at.desc(), Policy.version.desc())
        return list((await session.execute(stmt)).scalars().all())

    async def create_new_version(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        policy_id: UUID,
        actor_id: UUID,
        allowed_action_types: list[str] | None = None,
        rules: PolicyRules | None = None,
        required_approvals: int | None = None,
        approval_ttl_sec: int | None = None,
        correlation_id: str = "",
    ) -> Policy:
        """Archive the prior policy row and insert an immutable bumped version."""
        previous = await self.get_policy(session, workspace_id=workspace_id, policy_id=policy_id)
        new_rules = rules if rules is not None else PolicyRules.model_validate(previous.rules or {})
        if not new_rules.require_human_approval:
            raise ConflictError(
                "Policies cannot disable mandatory human approval.",
                code="safety_invariant_violation",
            )
        previous.is_active = False
        updated = Policy(
            workspace_id=workspace_id,
            name=previous.name,
            version=previous.version + 1,
            is_active=True,
            allowed_action_types=(
                list(allowed_action_types)
                if allowed_action_types is not None
                else list(previous.allowed_action_types or [])
            ),
            rules=new_rules.model_dump(mode="json"),
            required_approvals=(
                max(1, required_approvals)
                if required_approvals is not None
                else previous.required_approvals
            ),
            approval_ttl_sec=(
                max(60, approval_ttl_sec)
                if approval_ttl_sec is not None
                else previous.approval_ttl_sec
            ),
        )
        await PolicyRepository(session).add_policy(updated)
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="policy.versioned",
                resource_type="policy",
                resource_id=updated.id,
                correlation_id=correlation_id or str(updated.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"previous_id": str(previous.id), "version": updated.version},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        return updated

    async def archive_policy(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        policy_id: UUID,
        actor_id: UUID,
        correlation_id: str = "",
    ) -> Policy:
        """Soft-deactivate a policy while preserving historical audit records."""
        pol = await self.get_policy(session, workspace_id=workspace_id, policy_id=policy_id)
        pol.is_active = False
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="policy.archived",
                resource_type="policy",
                resource_id=pol.id,
                correlation_id=correlation_id or str(pol.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"version": pol.version},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        await session.flush()
        return pol

    async def evaluate_for_workspace(
        self,
        session: AsyncSession,
        *,
        inp: PolicyEvaluationInput,
        remediation_action_id: UUID | None = None,
    ) -> PolicyEvaluationResult:
        """Evaluate ``inp`` deterministically against active workspace policies."""
        active_rows = await self.list_policies(
            session, workspace_id=inp.workspace_id, active_only=True
        )
        result = evaluate_policy(inp, [_to_snapshot(r) for r in active_rows])
        if remediation_action_id is not None and result.matched_policy_id is not None:
            await PolicyRepository(session).append_decision(
                PolicyDecision(
                    workspace_id=inp.workspace_id,
                    policy_id=result.matched_policy_id,
                    policy_version=result.matched_policy_version or 1,
                    remediation_action_id=remediation_action_id,
                    decision=result.outcome.value,
                    phase=PolicyDecisionPhase.PROPOSAL.value,
                    reasons=list(result.reasons),
                    evaluated_at=result.evaluated_at,
                )
            )
        return result


class ApprovalService:
    """Manages immutable proposal binding, human approval lifecycle, and expiry."""

    async def create_approval_request(
        self,
        session: AsyncSession,
        *,
        proposal: RemediationAction,
        evaluation: PolicyEvaluationResult,
        correlation_id: str = "",
    ) -> ApprovalRequest:
        """Create a pending approval request ONLY when policy requires approval."""
        if evaluation.outcome is not PolicyDecisionOutcome.REQUIRE_APPROVAL:
            raise ConflictError(
                "Cannot create approval request for a denied action proposal.",
                code="policy_denied",
            )
        _def, validated_params = validate_allowlisted_action(
            action_type=proposal.action_type,
            target_service=proposal.target_service,
            parameters=dict(proposal.parameters or {}),
        )
        params_hash = compute_canonical_params_hash(
            action_type=proposal.action_type,
            target_service=proposal.target_service,
            parameters=validated_params,
        )
        if params_hash != proposal.params_hash:
            raise ConflictError(
                "Proposal parameters digest mismatch; re-evaluation required.",
                code="proposal_binding_mismatch",
            )

        now = datetime.now(tz=UTC)
        req = ApprovalRequest(
            workspace_id=proposal.workspace_id,
            incident_id=proposal.incident_id,
            remediation_action_id=proposal.id,
            status=ApprovalStatus.PENDING.value,
            action_params_hash=params_hash,
            required_approvals=max(1, evaluation.required_approvals),
            expires_at=now + timedelta(seconds=max(60, evaluation.approval_ttl_sec)),
        )
        await ApprovalRepository(session).add_request(req)
        proposal.status = RemediationStatus.AWAITING_APPROVAL.value
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=proposal.workspace_id,
                actor_type="system",
                action="approval.requested",
                resource_type="approval_request",
                resource_id=req.id,
                correlation_id=correlation_id or str(req.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={
                    "remediation_action_id": str(proposal.id),
                    "params_hash": params_hash,
                    "expires_at": req.expires_at.isoformat(),
                },
                occurred_at=now,
            )
        )
        return req

    async def get_request(
        self, session: AsyncSession, *, workspace_id: UUID, approval_id: UUID
    ) -> ApprovalRequest:
        """Fetch an approval request scoped to ``workspace_id``."""
        req = await ApprovalRepository(session).get_request(
            workspace_id=workspace_id, approval_request_id=approval_id
        )
        if req is None:
            raise NotFoundError("Approval request not found.", code="approval_not_found")
        return req

    async def list_requests(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        status_filter: str | None = None,
    ) -> list[ApprovalRequest]:
        """List approval requests scoped to ``workspace_id``."""
        stmt = select(ApprovalRequest).where(ApprovalRequest.workspace_id == workspace_id)
        if status_filter:
            stmt = stmt.where(ApprovalRequest.status == status_filter)
        stmt = stmt.order_by(ApprovalRequest.created_at.desc())
        return list((await session.execute(stmt)).scalars().all())

    async def decide(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        approval_id: UUID,
        approver_id: UUID,
        approver_type: str,
        decision: ApprovalDecisionValue,
        comment: str | None = None,
        correlation_id: str = "",
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Record an authorized human decision bound to the exact proposal digest.

        Enforces:
        - Rejects non-human actors (AI agents / workers cannot approve).
        - Rejects expired, already-decided, or tampered-proposal requests.
        - Never executes remediation or marks recovery complete.
        """
        if approver_type != "user":
            raise ForbiddenError(
                "Only authenticated human reviewers may decide approvals.",
                code="non_human_approver_denied",
            )
        current = now or datetime.now(tz=UTC)
        req = await self.get_request(session, workspace_id=workspace_id, approval_id=approval_id)
        if req.status != ApprovalStatus.PENDING.value:
            raise ConflictError(
                f"Approval request is already in terminal state '{req.status}'.",
                code="approval_already_decided",
            )
        if current >= req.expires_at:
            req.status = ApprovalStatus.EXPIRED.value
            req.decided_at = current
            await session.flush()
            raise ConflictError("Approval request has expired.", code="approval_expired")

        proposal = await session.get(RemediationAction, req.remediation_action_id)
        if proposal is None or proposal.params_hash != req.action_params_hash:
            req.status = ApprovalStatus.CANCELLED.value
            await session.flush()
            raise ConflictError(
                "Proposal binding changed; approval invalidated.",
                code="proposal_binding_mismatch",
            )

        await ApprovalRepository(session).append_decision(
            ApprovalDecision(
                workspace_id=workspace_id,
                approval_request_id=req.id,
                approver_id=approver_id,
                decision=decision.value,
                comment=comment,
                action_params_hash=req.action_params_hash,
                decided_at=current,
            )
        )
        if decision is ApprovalDecisionValue.APPROVE:
            req.status = ApprovalStatus.APPROVED.value
            proposal.status = RemediationStatus.APPROVED.value
            action_name = "approval.approved"
        else:
            req.status = ApprovalStatus.REJECTED.value
            proposal.status = RemediationStatus.REJECTED.value
            action_name = "approval.rejected"
        req.decided_at = current

        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=approver_id,
                action=action_name,
                resource_type="approval_request",
                resource_id=req.id,
                correlation_id=correlation_id or str(req.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={
                    "remediation_action_id": str(proposal.id),
                    "params_hash": req.action_params_hash,
                    "remediation_executed": False,
                },
                occurred_at=current,
            )
        )
        await session.flush()
        return req


def serialize_policy(pol: Policy) -> dict[str, Any]:
    """Serialize a policy row safely without exposing internal details."""
    return {
        "id": str(pol.id),
        "workspace_id": str(pol.workspace_id),
        "name": pol.name,
        "version": pol.version,
        "is_active": pol.is_active,
        "allowed_action_types": list(pol.allowed_action_types or []),
        "rules": pol.rules,
        "required_approvals": pol.required_approvals,
        "approval_ttl_sec": pol.approval_ttl_sec,
    }


def serialize_approval(req: ApprovalRequest) -> dict[str, Any]:
    """Serialize an approval request safely for human review."""
    return {
        "id": str(req.id),
        "workspace_id": str(req.workspace_id),
        "incident_id": str(req.incident_id),
        "remediation_action_id": str(req.remediation_action_id),
        "status": req.status,
        "action_params_hash": req.action_params_hash,
        "required_approvals": req.required_approvals,
        "expires_at": req.expires_at.isoformat(),
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
    }


__all__ = [
    "ApprovalService",
    "PolicyService",
    "SafetyMetricsSnapshot",
    "serialize_approval",
    "serialize_policy",
]
