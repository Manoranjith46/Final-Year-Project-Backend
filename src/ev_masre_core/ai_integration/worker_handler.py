"""Phase 7 worker handler invoking the independent AI service over HttpAIGateway."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.ai_integration.gateway import AIGatewayError, AIGatewayProtocol
from ev_masre_core.ai_integration.mapper import build_core_incident_payload
from ev_masre_core.ai_integration.service import InvestigationService
from ev_masre_core.ai_integration.validator import validate_investigation_response
from ev_masre_core.persistence.enums import InvestigationStatus
from ev_masre_core.persistence.models.incidents import EvidenceRecord as CoreEvidenceRow
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.persistence.models.investigations import Investigation
from ev_masre_core.shared.errors import DependencyUnavailableError
from ev_masre_core.workflows.contracts import FailureCategory
from ev_masre_core.workflows.handlers import JobContext, JobExecutionError, JobHandler, JobOutcome


def create_ai_investigation_handler(
    *,
    gateway: AIGatewayProtocol,
    service: InvestigationService,
) -> JobHandler:
    """Build a typed ``ai.investigation`` worker handler backed by ``gateway``."""

    async def _handle(session: AsyncSession, ctx: JobContext) -> JobOutcome:
        inv_raw = ctx.envelope.aggregate_id
        if inv_raw is None:
            raise JobExecutionError(
                "Missing investigation_id in job envelope.",
                category=FailureCategory.INVALID_CONFIG,
            )
        inv_id = UUID(str(inv_raw))
        investigation = await session.get(Investigation, inv_id)
        if investigation is None:
            raise JobExecutionError(
                "Investigation record not found.",
                category=FailureCategory.INVALID_CONFIG,
            )

        if investigation.status in {
            InvestigationStatus.COMPLETED.value,
            InvestigationStatus.PARTIAL.value,
            InvestigationStatus.INCONCLUSIVE.value,
        }:
            return JobOutcome(status="succeeded", reason="already_completed")

        incident = await session.get(Incident, investigation.incident_id)
        if incident is None:
            raise JobExecutionError(
                "Referenced incident not found.",
                category=FailureCategory.INVALID_CONFIG,
            )

        ev_stmt = select(CoreEvidenceRow).where(
            CoreEvidenceRow.workspace_id == investigation.workspace_id,
            CoreEvidenceRow.incident_id == incident.id,
        )
        evidence_rows = list((await session.execute(ev_stmt)).scalars().all())
        authorized_ids = frozenset(row.external_evidence_id or str(row.id) for row in evidence_rows)

        payload = build_core_incident_payload(
            incident=incident,
            evidence_rows=evidence_rows,
            trace_id=investigation.trace_id,
        )

        investigation.status = InvestigationStatus.RUNNING.value
        investigation.started_at = investigation.started_at or datetime.now(tz=UTC)
        await session.flush()

        try:
            gw_result = await gateway.investigate(
                payload,
                correlation_id=ctx.correlation_id,
                idempotency_key=f"inv:{investigation.id}:{ctx.attempt}",
            )
        except DependencyUnavailableError as exc:
            raise JobExecutionError(
                str(exc), category=FailureCategory.PROVIDER_UNAVAILABLE
            ) from exc
        except AIGatewayError as exc:
            if exc.ambiguous:
                raise JobExecutionError(
                    "AI investigation timed out with ambiguous remote state.",
                    category=FailureCategory.CONNECTION_TIMEOUT,
                ) from exc
            category = (
                FailureCategory.TRANSIENT_CONNECTOR
                if exc.retryable
                else FailureCategory.PERMANENT_PROVIDER
            )
            raise JobExecutionError(str(exc), category=category) from exc

        validation = validate_investigation_response(
            gw_result.response,
            expected_incident_id=str(incident.id),
            expected_trace_id=investigation.trace_id,
            contract_version=gw_result.contract_version,
            authorized_core_evidence_ids=authorized_ids,
        )
        if not validation.valid:
            investigation.status = InvestigationStatus.FAILED.value
            investigation.failure_category = "invalid_ai_response"
            investigation.errors = [{"code": err} for err in validation.errors]
            await session.flush()
            raise JobExecutionError(
                "AI response failed safety or citation validation.",
                category=FailureCategory.INVALID_MESSAGE_SCHEMA,
            )

        measurements = await service.persist_investigation_result(
            session,
            investigation=investigation,
            incident=incident,
            response=gw_result.response,
            transport_duration_ms=gw_result.transport_duration_ms,
            contract_version=gw_result.contract_version,
            correlation_id=ctx.correlation_id,
        )
        return JobOutcome(
            status="succeeded",
            checkpoint={
                "investigation_id": str(investigation.id),
                "verdict": measurements.verification_verdict,
                "agent_count": measurements.agent_execution_count,
                "transport_duration_ms": measurements.transport_duration_ms,
            },
        )

    return _handle


__all__ = ["create_ai_investigation_handler"]
