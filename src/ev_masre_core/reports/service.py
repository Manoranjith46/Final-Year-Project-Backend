"""Async incident report queueing, generation, download, and retention service."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.persistence.enums import (
    AuditOutcome,
    JobStatus,
    OutboxStatus,
    ReportFormat,
    ReportStatus,
)
from ev_masre_core.persistence.models.incidents import EvidenceRecord as CoreEvidenceRow
from ev_masre_core.persistence.models.incidents import Incident, IncidentEvent
from ev_masre_core.persistence.models.investigations import (
    Diagnosis,
    Investigation,
    VerificationResult,
)
from ev_masre_core.persistence.models.safety import (
    ApprovalRequest,
    PolicyDecision,
    RecoveryCheck,
    RemediationAction,
)
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord, OutboxEvent, Report
from ev_masre_core.persistence.repositories.base import Page, PaginationParams
from ev_masre_core.persistence.repositories.workflow import (
    AuditRepository,
    JobRepository,
    OutboxRepository,
    ReportRepository,
)
from ev_masre_core.reports.generator import assemble_report_document, render_report
from ev_masre_core.reports.storage import LocalArtifactStore
from ev_masre_core.shared.errors import ConflictError, NotFoundError
from ev_masre_core.workflows.contracts import CURRENT_MESSAGE_SCHEMA_VERSION
from ev_masre_core.workflows.streams import stream_name_for_env


class ReportService:
    """Manages report requests, durable generation, verified downloads, and retention."""

    def __init__(
        self,
        *,
        artifact_store: LocalArtifactStore | None = None,
        environment: str = "development",
    ) -> None:
        """Initialize service with sandboxed local artifact store."""
        self._store = artifact_store or LocalArtifactStore(Path("./artifacts/reports"))
        self._environment = environment

    async def request_report(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        incident_id: UUID,
        fmt: ReportFormat,
        include_evidence: bool,
        include_audit: bool,
        actor_id: UUID,
        correlation_id: str,
    ) -> tuple[Report, JobRecord]:
        """Atomically create a queued report row, durable job, and outbox event."""
        inc_stmt = select(Incident).where(
            Incident.workspace_id == workspace_id,
            Incident.id == incident_id,
        )
        incident = (await session.execute(inc_stmt)).scalar_one_or_none()
        if incident is None:
            raise NotFoundError("Incident not found.", code="incident_not_found")

        now = datetime.now(tz=UTC)
        report = Report(
            workspace_id=workspace_id,
            incident_id=incident.id,
            format=fmt.value,
            status=ReportStatus.QUEUED.value,
            generated_by=actor_id,
            content_json={
                "include_evidence": include_evidence,
                "include_audit": include_audit,
            },
        )
        await ReportRepository(session).add(report)

        job = JobRecord(
            workspace_id=workspace_id,
            job_type="report.generate",
            correlation_id=correlation_id or str(report.id),
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=3,
            checkpoint={"report_id": str(report.id), "incident_id": str(incident.id)},
        )
        await JobRepository(session).add(job)
        await OutboxRepository(session).add(
            OutboxEvent(
                workspace_id=workspace_id,
                stream_name=stream_name_for_env(environment=self._environment, base_name="jobs"),
                event_type="report.generate",
                schema_version=CURRENT_MESSAGE_SCHEMA_VERSION,
                aggregate_type="report",
                aggregate_id=report.id,
                payload={"job_id": str(job.id), "report_id": str(report.id)},
                correlation_id=correlation_id or str(report.id),
                status=OutboxStatus.PENDING.value,
                attempts=0,
                available_at=now,
            )
        )
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="report.requested",
                resource_type="report",
                resource_id=report.id,
                correlation_id=correlation_id or str(report.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"incident_id": str(incident.id), "format": fmt.value},
                occurred_at=now,
            )
        )
        return report, job

    async def generate_report_artifact(
        self,
        session: AsyncSession,
        *,
        report: Report,
        correlation_id: str = "",
    ) -> Report:
        """Assemble, render, store atomically, verify SHA-256, and finalize report row."""
        inc = await session.get(Incident, report.incident_id)
        if inc is None:
            report.status = ReportStatus.FAILED.value
            report.content_json = {"error": "incident_not_found"}
            await session.flush()
            return report

        report.status = ReportStatus.GENERATING.value
        await session.flush()

        options = dict(report.content_json or {})
        include_evidence = bool(options.get("include_evidence", True))
        include_audit = bool(options.get("include_audit", True))

        timeline_rows = list(
            (
                await session.execute(
                    select(IncidentEvent)
                    .where(
                        IncidentEvent.workspace_id == report.workspace_id,
                        IncidentEvent.incident_id == inc.id,
                    )
                    .order_by(IncidentEvent.occurred_at.asc())
                )
            )
            .scalars()
            .all()
        )
        evidence_rows = (
            list(
                (
                    await session.execute(
                        select(CoreEvidenceRow).where(
                            CoreEvidenceRow.workspace_id == report.workspace_id,
                            CoreEvidenceRow.incident_id == inc.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if include_evidence
            else []
        )
        inv = (
            await session.execute(
                select(Investigation)
                .where(
                    Investigation.workspace_id == report.workspace_id,
                    Investigation.incident_id == inc.id,
                )
                .order_by(Investigation.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        hyp_rows: list[Diagnosis] = []
        ver_row: VerificationResult | None = None
        if inv is not None:
            hyp_rows = list(
                (
                    await session.execute(
                        select(Diagnosis)
                        .where(Diagnosis.investigation_id == inv.id)
                        .order_by(Diagnosis.rank.asc())
                    )
                )
                .scalars()
                .all()
            )
            ver_row = (
                await session.execute(
                    select(VerificationResult).where(VerificationResult.investigation_id == inv.id)
                )
            ).scalar_one_or_none()
        rems = list(
            (
                await session.execute(
                    select(RemediationAction).where(
                        RemediationAction.workspace_id == report.workspace_id,
                        RemediationAction.incident_id == inc.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        pds = list(
            (
                await session.execute(
                    select(PolicyDecision).where(PolicyDecision.workspace_id == report.workspace_id)
                )
            )
            .scalars()
            .all()
        )
        approvals = list(
            (
                await session.execute(
                    select(ApprovalRequest).where(
                        ApprovalRequest.workspace_id == report.workspace_id,
                        ApprovalRequest.incident_id == inc.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        checks = list(
            (
                await session.execute(
                    select(RecoveryCheck).where(
                        RecoveryCheck.workspace_id == report.workspace_id,
                        RecoveryCheck.incident_id == inc.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        audits = (
            list(
                (
                    await session.execute(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == report.workspace_id,
                            AuditEvent.resource_id == inc.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if include_audit
            else []
        )

        doc = assemble_report_document(
            report_id=str(report.id),
            incident={
                "id": str(inc.id),
                "title": inc.title,
                "symptom_summary": inc.symptom_summary,
                "severity": inc.severity,
                "status": inc.status,
                "service_names": list(inc.service_names or []),
                "detected_at": inc.detected_at.isoformat() if inc.detected_at else None,
                "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None,
            },
            timeline=[
                {"event_type": t.event_type, "occurred_at": t.occurred_at.isoformat()}
                for t in timeline_rows
            ],
            evidence=[
                {
                    "external_evidence_id": e.external_evidence_id,
                    "source_agent": e.source_agent,
                    "summary": e.summary,
                }
                for e in evidence_rows
            ],
            investigation=(
                {
                    "id": str(inv.id),
                    "status": inv.status,
                    "verification_verdict": inv.verification_verdict,
                    "summary": inv.summary,
                }
                if inv is not None
                else None
            ),
            hypotheses=[
                {"rank": h.rank, "title": h.title, "summary": h.root_cause_summary}
                for h in hyp_rows
            ],
            verification=(
                {"verdict": ver_row.verdict, "safety_compliant": ver_row.safety_compliant}
                if ver_row is not None
                else None
            ),
            policy_decisions=[
                {"policy_version": p.policy_version, "decision": p.decision} for p in pds
            ],
            approvals=[
                {"status": a.status, "action_params_hash": a.action_params_hash} for a in approvals
            ],
            remediations=[
                {"action_type": r.action_type, "status": r.status, "origin": r.origin} for r in rems
            ],
            recovery_checks=[{"check_type": c.check_type, "status": c.status} for c in checks],
            audit_events=[
                {"action": a.action, "outcome": a.outcome, "occurred_at": a.occurred_at.isoformat()}
                for a in audits
            ],
            include_evidence=include_evidence,
            include_audit=include_audit,
        )

        payload_bytes, media_type, ext = render_report(doc, fmt=report.format)
        stored = self._store.write_bytes(
            workspace_id=report.workspace_id,
            report_id=report.id,
            extension=ext,
            data=payload_bytes,
        )
        report.storage_uri = stored.storage_key
        report.status = ReportStatus.READY.value
        report.content_json = {
            **options,
            "media_type": media_type,
            "extension": ext,
            "size_bytes": stored.size_bytes,
            "sha256": stored.sha256,
            "completeness": doc["completeness"],
        }
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=report.workspace_id,
                actor_type="system",
                action="report.generated",
                resource_type="report",
                resource_id=report.id,
                correlation_id=correlation_id or str(report.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"size_bytes": stored.size_bytes, "sha256": stored.sha256},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        await session.flush()
        return report

    async def get_report(
        self, session: AsyncSession, *, workspace_id: UUID, report_id: UUID
    ) -> Report:
        """Fetch report strictly scoped to ``workspace_id``."""
        rep = await ReportRepository(session).get_by_id(
            workspace_id=workspace_id, report_id=report_id
        )
        if rep is None:
            raise NotFoundError("Report not found.", code="report_not_found")
        return rep

    async def list_reports(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        incident_id: UUID | None = None,
        status_filter: str | None = None,
        format_filter: str | None = None,
        pagination: PaginationParams | None = None,
    ) -> Page[Report]:
        """List workspace reports with pagination and optional filters."""
        return await ReportRepository(session).list_by_workspace(
            workspace_id=workspace_id,
            incident_id=incident_id,
            status_filter=status_filter,
            format_filter=format_filter,
            pagination=pagination,
        )

    async def download_report(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        report_id: UUID,
        actor_id: UUID,
        correlation_id: str,
    ) -> tuple[bytes, str, str]:
        """Return verified artifact bytes, media type, and extension (never raw paths)."""
        report = await self.get_report(session, workspace_id=workspace_id, report_id=report_id)
        if report.status != ReportStatus.READY.value or not report.storage_uri:
            raise ConflictError(
                f"Report is not ready for download (status='{report.status}').",
                code="report_not_ready",
            )
        meta = dict(report.content_json or {})
        expected_sha = meta.get("sha256")
        try:
            data = self._store.read_verified(
                storage_key=report.storage_uri,
                expected_sha256=str(expected_sha) if expected_sha else None,
            )
        except FileNotFoundError as exc:
            raise NotFoundError("Report artifact is unavailable.", code="artifact_missing") from exc
        except ValueError as exc:
            raise ConflictError(str(exc), code="artifact_corrupted") from exc

        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="report.downloaded",
                resource_type="report",
                resource_id=report.id,
                correlation_id=correlation_id or str(report.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"size_bytes": len(data)},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        media_type = str(meta.get("media_type") or "application/octet-stream")
        ext = str(meta.get("extension") or report.format)
        return data, media_type, ext

    async def delete_report(
        self,
        session: AsyncSession,
        *,
        workspace_id: UUID,
        report_id: UUID,
        actor_id: UUID,
        correlation_id: str,
    ) -> None:
        """Delete report artifact & record without touching incident/audit history."""
        report = await self.get_report(session, workspace_id=workspace_id, report_id=report_id)
        if report.storage_uri:
            self._store.delete(storage_key=report.storage_uri)
        await AuditRepository(session).append(
            AuditEvent(
                workspace_id=workspace_id,
                actor_type="user",
                actor_id=actor_id,
                action="report.deleted",
                resource_type="report",
                resource_id=report.id,
                correlation_id=correlation_id or str(report.id),
                outcome=AuditOutcome.SUCCESS.value,
                event_metadata={"source_incident_preserved": True},
                occurred_at=datetime.now(tz=UTC),
            )
        )
        await session.delete(report)
        await session.flush()


def serialize_report(report: Report) -> dict[str, Any]:
    """Serialize report metadata strictly excluding internal storage paths."""
    meta = dict(report.content_json or {})
    return {
        "id": str(report.id),
        "workspace_id": str(report.workspace_id),
        "incident_id": str(report.incident_id),
        "investigation_id": str(report.investigation_id) if report.investigation_id else None,
        "format": report.format,
        "status": report.status,
        "size_bytes": meta.get("size_bytes"),
        "sha256": meta.get("sha256"),
        "completeness": meta.get("completeness"),
        "generated_by": str(report.generated_by) if report.generated_by else None,
        "created_at": report.created_at.isoformat() if report.created_at else None,
    }


__all__ = ["ReportService", "serialize_report"]
