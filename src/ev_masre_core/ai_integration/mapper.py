"""Maps authorized Core incident + evidence records to ``CoreIncidentPayload``."""

from __future__ import annotations

import json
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
    services = list(incident.service_names) if incident.service_names else ["unknown-service"]
    primary_service = services[0]

    metric_samples: list[dict[str, Any]] = []
    log_records: list[dict[str, Any]] = []
    change_records: list[dict[str, Any]] = []
    evidence_refs: list[dict[str, Any]] = []

    for row in bounded_rows:
        evidence_id = row.external_evidence_id or str(row.id)
        safe_summary = redact_sensitive_text(row.summary or "")
        safe_prov = _redact_mapping(dict(row.provenance or {}))
        observed_iso = row.observed_at.isoformat() if row.observed_at else None
        evidence_refs.append(
            {
                "evidence_id": evidence_id,
                "source_agent": row.source_agent,
                "observed_at": observed_iso,
                "provenance": safe_prov,
            }
        )

        # Map ONLY real, present fields into AI's strict TelemetrySnapshot /
        # ChangeSnapshot schemas. Never fabricate metric values, logs, or commits.
        if row.source_agent == "code_change":
            if safe_summary and row.observed_at is not None:
                change_type_raw = str(safe_prov.get("change_type", "code")).lower()
                change_type = (
                    change_type_raw
                    if change_type_raw in {"code", "config", "dependency", "infra"}
                    else "code"
                )
                change_records.append(
                    {
                        "change_id": evidence_id,
                        "change_type": change_type,
                        "timestamp": observed_iso,
                        "summary": safe_summary,
                        "repository": (
                            str(safe_prov["repository"]) if safe_prov.get("repository") else None
                        ),
                        "revision": (
                            str(safe_prov["revision"]) if safe_prov.get("revision") else None
                        ),
                        "environment": (
                            str(safe_prov["environment"]) if safe_prov.get("environment") else None
                        ),
                    }
                )
        else:
            metric_name = safe_prov.get("metric_name")
            metric_value = safe_prov.get("value")
            if (
                metric_name
                and isinstance(metric_value, (int, float))
                and not isinstance(metric_value, bool)
                and row.observed_at is not None
            ):
                metric_samples.append(
                    {
                        "service": str(safe_prov.get("service") or primary_service),
                        "metric_name": str(metric_name),
                        "value": float(metric_value),
                        "timestamp": observed_iso,
                        "unit": str(safe_prov["unit"]) if safe_prov.get("unit") else None,
                    }
                )
            elif safe_summary and row.observed_at is not None:
                labels = {
                    str(k): str(v)
                    for k, v in safe_prov.items()
                    if isinstance(v, (str, int, float, bool))
                }
                labels["evidence_id"] = evidence_id
                labels["source_agent"] = row.source_agent
                log_records.append(
                    {
                        "service": str(safe_prov.get("service") or primary_service),
                        "severity": str(safe_prov.get("severity") or "INFO"),
                        "message": safe_summary,
                        "timestamp": observed_iso,
                        "trace_id": trace_id,
                        "labels": labels,
                    }
                )

    telemetry_input: dict[str, Any] = {}
    if metric_samples or log_records:
        telemetry_input = {
            "snapshot": {
                "metrics": metric_samples,
                "logs": log_records,
                "traces": [],
            }
        }

    code_change_input: dict[str, Any] = {}
    if change_records:
        code_change_input = {
            "snapshot": {
                "changes": change_records,
            }
        }

    symptom = redact_sensitive_text(incident.symptom_summary or incident.title)
    return CoreIncidentPayload(
        incident_id=str(incident_id),
        trace_id=trace_id,
        service_names=services,
        incident_window=TimeWindow(start=start_ts, end=end_ts),
        baseline_window=TimeWindow(start=baseline_start, end=start_ts),
        symptom_summary=symptom,
        telemetry_input=telemetry_input,
        code_change_input=code_change_input,
        investigation_timeout_seconds=investigation_timeout_seconds,
        max_refinement_retries=max_refinement_retries,
        enable_verification_llm=enable_verification_llm,
        metadata={
            "workspace_id": str(workspace_id),
            "project_id": str(incident.project_id),
            "severity": str(incident.severity),
            "core_evidence_count": str(len(bounded_rows)),
            "core_evidence_refs": json.dumps(evidence_refs, separators=(",", ":"), default=str),
        },
    )


__all__ = ["build_core_incident_payload", "redact_sensitive_text"]
