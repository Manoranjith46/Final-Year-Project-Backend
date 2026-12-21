"""Workspace-scoped repository for investigations and AI execution metadata."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.models.investigations import (
    AgentExecutionRun,
    Diagnosis,
    Investigation,
    VerificationResult,
)
from ev_masre_core.persistence.repositories.base import (
    Page,
    PaginationParams,
    translate_integrity_error,
)


class InvestigationRepository:
    """Strictly scoped persistence for investigation runs and AI outputs."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository to an active async session."""
        self._session = session

    async def add(self, investigation: Investigation) -> Investigation:
        """Persist a new investigation run."""
        self._session.add(investigation)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="investigation") from exc
        return investigation

    async def get_by_id(
        self,
        *,
        workspace_id: UUID,
        investigation_id: UUID,
    ) -> Investigation | None:
        """Fetch an investigation strictly scoped by ``workspace_id``."""
        stmt = select(Investigation).where(
            Investigation.workspace_id == workspace_id,
            Investigation.id == investigation_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_incident(
        self,
        *,
        workspace_id: UUID,
        incident_id: UUID,
        pagination: PaginationParams | None = None,
    ) -> Page[Investigation]:
        """List investigations for an incident in ``workspace_id``."""
        page = pagination or PaginationParams()
        stmt = (
            select(Investigation)
            .where(
                Investigation.workspace_id == workspace_id,
                Investigation.incident_id == incident_id,
            )
            .order_by(Investigation.created_at.desc(), Investigation.id.desc())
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

    async def add_agent_run(self, run: AgentExecutionRun) -> AgentExecutionRun:
        """Persist a per-agent execution metadata record."""
        self._session.add(run)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="agent_execution_run") from exc
        return run

    async def add_diagnosis(self, diagnosis: Diagnosis) -> Diagnosis:
        """Persist a ranked root-cause hypothesis."""
        self._session.add(diagnosis)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="diagnosis") from exc
        return diagnosis

    async def add_verification_result(self, result_row: VerificationResult) -> VerificationResult:
        """Persist the verification outcome for an investigation."""
        self._session.add(result_row)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise translate_integrity_error(exc, entity="verification_result") from exc
        return result_row
