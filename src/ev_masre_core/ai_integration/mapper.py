"""Maps authorized Core incident + evidence records to ``CoreIncidentPayload``."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any
from uuid import UUID

from ev_masre_core.ai_integration.contracts import CoreIncidentPayload, TimeWindow
from ev_masre_core.persistence.models.incidents import EvidenceRecord as CoreEvidenceRow
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.shared.errors import ForbiddenError

_SECRET_PATTERN = re.compile(
    r"(?i)(password|secret|api[_-]?key|token|authorization|bearer)\s*[:=]\s*[^\s,;\"']+"
)


def redact_sensitive_text(text: str) -> str:
    """Redact credential-like patterns before sending operational text to AI."""
    return _SECRET_PATTERN.sub(r"\1=[REDACTED]", text)


def _redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if any(tok in key.lower() for tok in ("secret", "password", "token", "api_key", "key")):
            cleaned[key] = "[REDACTED]"
        elif isinstance(value, str):
            cleaned[key] = redact_sensitive_text(value)
        elif isinstance(value, dict):
            cleaned[key] = _redact_mapping(value)
        else:
            cleaned[key] = value
    return cleaned


def build_core_incident_payload(
    *,
    incident: Incident,
    evidence_rows: list[CoreEvidenceRow],
    trace_id: str,
    window_minutes: int = 15,
    max_evidence_items: int = 50,
    investigation_timeout_seconds: float = 45.0,
    max_refinement_retries: int = 1,
    enable_verification_llm: bool = True,
) -> CoreIncidentPayload:
    """Construct a validated, redacted, tenant-isolated ``CoreIncidentPayload``.

    Raises:
        ForbiddenError: If any supplied evidence row belongs to another workspace
            or incident.
    """
    workspace_id: UUID = incident.workspace_id
    incident_id: UUID = incident.id
    for row in evidence_rows:
        if row.workspace_id != workspace_id or row.incident_id != incident_id:
            raise ForbiddenError(
                "Evidence record does not belong to the authorized incident workspace.",
                code="cross_tenant_evidence_denied",
            )

    end_ts = incident.detected_at
    start_ts = end_ts - timedelta(minutes=max(1, window_minutes))
    baseline_start = start_ts - timedelta(minutes=max(1, window_minutes))

    bounded_rows = evidence_rows[: max(1, max_evidence_items)]
    telemetry_items: list[dict[str, Any]] = []
    change_items: list[dict[str, Any]] = []
    for row in bounded_rows:
        safe_item = {
            "evidence_id": row.external_evidence_id or str(row.id),
            "source_agent": row.source_agent,
            "summary": redact_sensitive_text(row.summary or ""),
            "provenance": _redact_mapping(dict(row.provenance or {})),
            "observed_at": row.observed_at.isoformat() if row.observed_at else None,
        }
        if row.source_agent == "code_change":
            change_items.append(safe_item)
        else:
            telemetry_items.append(safe_item)

    symptom = redact_sensitive_text(incident.symptom_summary or incident.title)
    services = list(incident.service_names) if incident.service_names else ["unknown-service"]
    return CoreIncidentPayload(
        incident_id=str(incident_id),
        trace_id=trace_id,
        service_names=services,
        incident_window=TimeWindow(start=start_ts, end=end_ts),
        baseline_window=TimeWindow(start=baseline_start, end=start_ts),
        symptom_summary=symptom,
        telemetry_input={"core_evidence": telemetry_items} if telemetry_items else {},
        code_change_input={"core_evidence": change_items} if change_items else {},
        investigation_timeout_seconds=investigation_timeout_seconds,
        max_refinement_retries=max_refinement_retries,
        enable_verification_llm=enable_verification_llm,
        metadata={
            "workspace_id": str(workspace_id),
            "project_id": str(incident.project_id),
            "severity": incident.severity,
            "core_evidence_count": len(bounded_rows),
        },
    )


__all__ = ["build_core_incident_payload", "redact_sensitive_text"]
