"""Investigation orchestration service, result persistence, and agent metadata."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.ai_integration.contracts import (
    CANONICAL_AGENT_IDS,
    CONTRACT_VERSION,
    CoreInvestigationResponse,
)
from ev_masre_core.persistence.enums import (
    AuditOutcome,
    InvestigationStatus,
    JobStatus,
    OutboxStatus,
    RemediationStatus,
)
from ev_masre_core.persistence.models.incidents import Incident, IncidentEvent
from ev_masre_core.persistence.models.investigations import (
    AgentExecutionRun,
    Diagnosis,
    Investigation,
    VerificationResult,
)
from ev_masre_core.persistence.models.safety import RemediationAction
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord, OutboxEvent
from ev_masre_core.persistence.repositories.investigations import InvestigationRepository
from ev_masre_core.persistence.repositories.workflow import (
    AuditRepository,
    JobRepository,
    OutboxRepository,
)
from ev_masre_core.shared.errors import ConflictError, NotFoundError
from ev_masre_core.workflows.contracts import CURRENT_MESSAGE_SCHEMA_VERSION, JobType
from ev_masre_core.workflows.streams import stream_name_for_env

AGENT_DESCRIPTORS: tuple[dict[str, Any], ...] = (
    {
        "agent_id": "telemetry",
        "display_name": "Telemetry Agent",
        "stage": 1,
        "requires_llm": False,
        "requires_embeddings": False,
        "description": "Deterministic metric/log/trace anomaly detection.",
    },
    {
        "agent_id": "code_change",
        "display_name": "Code/Change Agent",
        "stage": 1,
        "requires_llm": False,
        "requires_embeddings": False,
        "description": "Correlates commits and deployment changes within incident window.",
    },
    {
        "agent_id": "knowledge",
        "display_name": "Knowledge (RAG) Agent",
        "stage": 1,
        "requires_llm": False,
        "requires_embeddings": True,
        "description": "Retrieves grounded runbooks and prior incidents from Qdrant.",
    },
    {
        "agent_id": "diagnosis",
        "display_name": "Diagnosis Agent",
        "stage": 2,
        "requires_llm": True,
        "requires_embeddings": False,
        "description": "Synthesizes ranked evidence-linked root-cause hypotheses.",
    },
    {
        "agent_id": "verification",
        "display_name": "Verification Agent",
        "stage": 3,
        "requires_llm": True,
        "requires_embeddings": False,
        "description": "Audits citations, causality, coverage, and safety invariants.",
    },
)


def _canonical_params_hash(action_type: str, target_service: str, params: dict[str, Any]) -> str:
    raw = json.dumps(
        {"action_type": action_type, "target_service": target_service, "parameters": params},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class InvestigationMeasurements:
    """Actual recorded measurements for research & observability (no fabricated values)."""

    queue_wait_ms: float | None
    transport_duration_ms: float | None
    ai_execution_duration_ms: float | None
    total_duration_ms: float | None
    agent_execution_count: int
    total_input_tokens: int | None
    total_output_tokens: int | None
    total_tokens: int | None
    verification_verdict: str
    contract_version: str
    measurement_source: str  # "fixture" | "live_provider"


class InvestigationService:
    """Manages durable investigations, retries, results, and agent execution history."""

    def __init__(self, *, environment: str = "development") -> None:
        """Initialize service with target environment for stream naming."""
        self._environment = environment

    async def start_investigation(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        incident_id: UUID,
        actor_id: UUID,
        correlation_id: str,
        enable_verification_llm: bool = True,
        max_refinement_retries: int = 1,
    ) -> tuple[Investigation, JobRecord]:
        """Atomically create an investigation, durable job, and pending outbox event."""
        inc_stmt = select(Incident).where(
            Incident.workspace_id == workspace_id,
            Incident.id == incident_id,
        )
        incident = (await session.execute(inc_stmt)).scalar_one_or_none()
        if incident is None:
            raise NotFoundError("Incident not found.", code="incident_not_found")

        # Prevent unintended duplicate active investigation runs for the same incident.
        active_stmt = select(Investigation).where(
            Investigation.workspace_id == workspace_id,
            Investigation.incident_id == incident_id,
            Investigation.status.in_(
                [InvestigationStatus.QUEUED.value, InvestigationStatus.RUNNING.value]
            ),
        )
        existing = (await session.execute(active_stmt.limit(1))).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(
                "An investigation is already queued or running for this incident.",
                code="investigation_already_active",
            )

        now = datetime.now(tz=UTC)
        trace_id = f"trace-{uuid4().hex}"
        inv = Investigation(
            workspace_id=workspace_id,
            project_id=incident.project_id,
            incident_id=incident.id,
            trace_id=trace_id,
            contract_version=CONTRACT_VERSION,
            status=InvestigationStatus.QUEUED.value,
            approval_required=True,
            remediation_executed=False,
        )
        inv_repo = InvestigationRepository(session)
        await inv_repo.add(inv)

        job = JobRecord(
            workspace_id=workspace_id,
            job_type=JobType.AI_INVESTIGATION_PENDING.value,
            correlation_id=correlation_id,
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=3,
            checkpoint={
                "investigation_id": str(inv.id),
                "incident_id": str(incident.id),
                "project_id": str(incident.project_id),
                "enable_verification_llm": enable_verification_llm,
                "max_refinement_retries": max(0, min(max_refinement_retries, 1)),
            },
        )
        await JobRepository(session).add(job)

        outbox = OutboxEvent(
            workspace_id=workspace_id,
            stream_name=stream_name_for_env(environment=self._environment, base_name="jobs"),
            event_type=JobType.AI_INVESTIGATION_PENDING.value,
            schema_version=CURRENT_MESSAGE_SCHEMA_VERSION,
            aggregate_type="investigation",
            aggregate_id=inv.id,
            payload={
                "job_id": str(job.id),
                "investigation_id": str(inv.id),
                "incident_id": str(incident.id),
                "project_id": str(incident.project_id),
            },
            correlation_id=correlation_id,
            status=OutboxStatus.PENDING.value,
            attempts=0,
            available_at=now,
        )
        await OutboxRepository(session).add(outbox)

        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="investigation.requested",
                resource_type="investigation",
                resource_id=inv.id,
                correlation_id=correlation_id,
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"incident_id": str(incident.id), "trace_id": trace_id},
                occurred_at=now,
            )
        )
        return inv, job

    async def retry_investigation(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        investigation_id: UUID,
        actor_id: UUID,
        correlation_id: str,
    ) -> tuple[Investigation, JobRecord]:
        """Enqueue a new investigation attempt preserving prior history."""
        inv_repo = InvestigationRepository(session)
        previous = await inv_repo.get_by_id(
            workspace_id=workspace_id, investigation_id=investigation_id
        )
        if previous is None:
            raise NotFoundError("Investigation not found.", code="investigation_not_found")
        if previous.status not in {
            InvestigationStatus.FAILED.value,
            InvestigationStatus.CANCELLED.value,
            InvestigationStatus.PARTIAL.value,
            InvestigationStatus.INCONCLUSIVE.value,
        }:
            raise ConflictError(
                f"Cannot retry investigation in status '{previous.status}'.",
                code="invalid_investigation_retry_state",
            )
        return await self.start_investigation(
            session,
            workspace_id=workspace_id,
            incident_id=previous.incident_id,
            actor_id=actor_id,
            correlation_id=correlation_id,
        )

    async def get_investigation(
        self, session: AsyncSession, *, workspace_id: UUID, investigation_id: UUID
    ) -> Investigation:
        """Fetch an investigation strictly scoped to ``workspace_id``."""
        inv = await InvestigationRepository(session).get_by_id(
            workspace_id=workspace_id, investigation_id=investigation_id
        )
        if inv is None:
            raise NotFoundError("Investigation not found.", code="investigation_not_found")
        return inv

    async def get_hypotheses(
        self, session: AsyncSession, *, workspace_id: UUID, investigation_id: UUID
    ) -> list[Diagnosis]:
        """Return persisted ranked hypotheses ordered by rank."""
        await self.get_investigation(
            session, workspace_id=workspace_id, investigation_id=investigation_id
        )
        stmt = (
            select(Diagnosis)
            .where(
                Diagnosis.workspace_id == workspace_id,
                Diagnosis.investigation_id == investigation_id,
            )
            .order_by(Diagnosis.rank.asc())
        )
        return list((await session.execute(stmt)).scalars().all())

    async def get_verification(
        self, session: AsyncSession, *, workspace_id: UUID, investigation_id: UUID
    ) -> VerificationResult | None:
        """Return persisted verification outcome for an investigation."""
        await self.get_investigation(
            session, workspace_id=workspace_id, investigation_id=investigation_id
        )
        stmt = select(VerificationResult).where(
            VerificationResult.workspace_id == workspace_id,
            VerificationResult.investigation_id == investigation_id,
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def list_agent_executions(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        investigation_id: UUID | None = None,
        agent_id: str | None = None,
        limit: int = 50,
    ) -> list[AgentExecutionRun]:
        """List actual stored agent execution records scoped to ``workspace_id``."""
        stmt = select(AgentExecutionRun).where(AgentExecutionRun.workspace_id == workspace_id)
        if investigation_id is not None:
            stmt = stmt.where(AgentExecutionRun.investigation_id == investigation_id)
        if agent_id is not None:
            stmt = stmt.where(AgentExecutionRun.agent_name == agent_id)
        stmt = stmt.order_by(AgentExecutionRun.created_at.desc()).limit(max(1, min(limit, 200)))
        return list((await session.execute(stmt)).scalars().all())

    async def get_agent_execution(
        self, session: AsyncSession, *, workspace_id: UUID, execution_id: UUID
    ) -> AgentExecutionRun:
        """Return one agent execution run strictly scoped to ``workspace_id``."""
        stmt = select(AgentExecutionRun).where(
            AgentExecutionRun.workspace_id == workspace_id,
            AgentExecutionRun.id == execution_id,
        )
        run = (await session.execute(stmt)).scalar_one_or_none()
        if run is None:
            raise NotFoundError("Agent execution not found.", code="agent_execution_not_found")
        return run

    async def persist_investigation_result(
        self,
        session: AsyncSession,
        *,
        investigation: Investigation,
        incident: Incident,
        response: CoreInvestigationResponse,
        transport_duration_ms: float | None = None,
        contract_version: str = CONTRACT_VERSION,
        correlation_id: str = "",
    ) -> InvestigationMeasurements:
        """Persist validated AI outputs transactionally without executing remediation."""
        now = datetime.now(tz=UTC)
        inv_repo = InvestigationRepository(session)

        investigation.status = response.investigation_status
        investigation.ai_status = response.investigation_status
        investigation.verification_verdict = response.verification_verdict.value
        investigation.confidence_score = Decimal(f"{response.calibrated_confidence.score:.3f}")
        investigation.confidence_level = response.calibrated_confidence.level.value
        investigation.summary = response.summary
        investigation.refinement_attempts = response.refinement_attempts
        investigation.approval_required = True
        investigation.remediation_executed = False
        investigation.total_duration_ms = response.total_duration_ms
        investigation.contract_version = contract_version
        investigation.warnings = list(response.warnings)
        investigation.errors = [err.model_dump(mode="json") for err in response.errors]
        investigation.token_usage = (
            response.total_usage.model_dump(mode="json")
            if response.total_usage is not None
            else None
        )
        investigation.completed_at = now

        # Persist ranked diagnosis hypotheses.
        for hyp in response.hypotheses:
            await inv_repo.add_diagnosis(
                Diagnosis(
                    workspace_id=investigation.workspace_id,
                    investigation_id=investigation.id,
                    incident_id=incident.id,
                    rank=hyp.rank,
                    title=hyp.title[:300],
                    root_cause_summary=hyp.root_cause_summary or hyp.title,
                    confidence_score=Decimal(f"{hyp.confidence:.3f}"),
                    confidence_level=hyp.confidence_level.value,
                    distinction_notes=list(hyp.distinction_notes),
                )
            )

        # Persist verification result.
        await inv_repo.add_verification_result(
            VerificationResult(
                workspace_id=investigation.workspace_id,
                investigation_id=investigation.id,
                verdict=response.verification_verdict.value,
                safety_compliant=True,
                calibrated_confidence=Decimal(f"{response.calibrated_confidence.score:.3f}"),
                checks_passed=[],
                issues_found=[],
                critique_for_retry=None,
            )
        )

        # Persist per-agent execution runs from trace_summary or stage_statuses.
        recorded_agents: set[str] = set()
        for span in response.trace_summary:
            if span.agent_name in recorded_agents:
                continue
            recorded_agents.add(span.agent_name)
            await inv_repo.add_agent_run(
                AgentExecutionRun(
                    workspace_id=investigation.workspace_id,
                    investigation_id=investigation.id,
                    agent_name=span.agent_name,
                    status=span.status.value,
                    model_provider=span.model_provider,
                    model_name=span.model_name,
                    duration_ms=span.duration_ms,
                    warnings=list(span.warnings),
                    started_at=span.started_at,
                    ended_at=span.ended_at,
                )
            )
        for agent_name, status_enum in response.stage_statuses.items():
            if agent_name in recorded_agents:
                continue
            recorded_agents.add(agent_name)
            await inv_repo.add_agent_run(
                AgentExecutionRun(
                    workspace_id=investigation.workspace_id,
                    investigation_id=investigation.id,
                    agent_name=agent_name,
                    status=status_enum.value,
                )
            )

        # Persist advisory recommended actions strictly as unauthorized "proposed" rows.
        for idx, action in enumerate(response.recommended_actions):
            default_svc = incident.service_names[0] if incident.service_names else "unknown-service"
            target = action.target_service or default_svc
            idem_key = f"ai:{investigation.id}:action:{idx}"
            params_hash = _canonical_params_hash(action.action_type, target, action.parameters)
            session.add(
                RemediationAction(
                    workspace_id=investigation.workspace_id,
                    incident_id=incident.id,
                    investigation_id=investigation.id,
                    action_type=action.action_type,
                    target_service=target,
                    description=action.description,
                    parameters=dict(action.parameters),
                    params_hash=params_hash,
                    risk_level=action.risk_level.value,
                    requires_human_approval=True,
                    status=RemediationStatus.PROPOSED.value,
                    origin="ai_advisory",
                    idempotency_key=idem_key,
                )
            )

        session.add(
            IncidentEvent(
                workspace_id=investigation.workspace_id,
                incident_id=incident.id,
                event_type="investigation.completed",
                actor_type="system",
                payload={
                    "investigation_id": str(investigation.id),
                    "status": response.investigation_status,
                    "verdict": response.verification_verdict.value,
                    "recommended_actions_count": len(response.recommended_actions),
                    "approval_required": True,
                    "remediation_executed": False,
                },
                occurred_at=now,
            )
        )
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=investigation.workspace_id,
                actor_type="system",
                action="investigation.persisted",
                resource_type="investigation",
                resource_id=investigation.id,
                correlation_id=correlation_id or response.trace_id,
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={
                    "status": response.investigation_status,
                    "verdict": response.verification_verdict.value,
                    "approval_required": True,
                    "remediation_executed": False,
                },
                occurred_at=now,
            )
        )
        await session.flush()

        usage = response.total_usage
        return InvestigationMeasurements(
            queue_wait_ms=None,
            transport_duration_ms=transport_duration_ms,
            ai_execution_duration_ms=response.total_duration_ms,
            total_duration_ms=response.total_duration_ms,
            agent_execution_count=len(recorded_agents),
            total_input_tokens=usage.input_tokens if usage is not None else None,
            total_output_tokens=usage.output_tokens if usage is not None else None,
            total_tokens=usage.total_tokens if usage is not None else None,
            verification_verdict=response.verification_verdict.value,
            contract_version=contract_version,
            measurement_source="fixture",
        )


def list_canonical_agents() -> list[dict[str, Any]]:
    """Return read-only metadata for the 5 canonical EV-MASRE AI agents."""
    return [dict(item) for item in AGENT_DESCRIPTORS]


def get_canonical_agent(agent_id: str) -> dict[str, Any] | None:
    """Look up canonical agent metadata by identifier."""
    if agent_id not in CANONICAL_AGENT_IDS:
        return None
    for item in AGENT_DESCRIPTORS:
        if item["agent_id"] == agent_id:
            return dict(item)
    return None


__all__ = [
    "AGENT_DESCRIPTORS",
    "InvestigationMeasurements",
    "InvestigationService",
    "get_canonical_agent",
    "list_canonical_agents",
]
