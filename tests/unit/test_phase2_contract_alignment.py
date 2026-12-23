"""Phase 2 contract alignment tests for Backend-to-AI HTTP integration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ev_masre_core.ai_integration.contracts import (
    ConfidenceAssessment,
    ConfidenceLevel,
    DiagnosisHypothesis,
    TokenUsage,
)
from ev_masre_core.ai_integration.mapper import build_core_incident_payload
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.persistence.models.incidents import EvidenceRecord as CoreEvidenceRow
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.shared.errors import ForbiddenError


def _make_incident() -> Incident:
    now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    return Incident(
        id=uuid4(),
        workspace_id=uuid4(),
        project_id=uuid4(),
        title="Checkout latency spike",
        symptom_summary="p99 latency spiked; api_key=super-secret-value",
        service_names=["checkout-api"],
        severity="high",
        correlation_id="corr-phase2-001",
        detected_at=now,
    )


def test_mapper_emits_strict_snapshots_without_core_evidence_field() -> None:
    incident = _make_incident()
    ts = incident.detected_at - timedelta(minutes=2)
    rows = [
        CoreEvidenceRow(
            id=uuid4(),
            workspace_id=incident.workspace_id,
            incident_id=incident.id,
            external_evidence_id="tel-metric-1",
            source_agent="telemetry",
            summary="Latency jumped to 950ms",
            provenance={"metric_name": "latency_p99_ms", "value": 950.0, "unit": "ms"},
            observed_at=ts,
        ),
        CoreEvidenceRow(
            id=uuid4(),
            workspace_id=incident.workspace_id,
            incident_id=incident.id,
            external_evidence_id="tel-log-1",
            source_agent="telemetry",
            summary="Timeout connecting upstream token=abc123",
            provenance={"severity": "ERROR"},
            observed_at=ts,
        ),
        CoreEvidenceRow(
            id=uuid4(),
            workspace_id=incident.workspace_id,
            incident_id=incident.id,
            external_evidence_id="chg-1",
            source_agent="code_change",
            summary="Lowered upstream timeout to 1s",
            provenance={"change_type": "config", "revision": "abc1234"},
            observed_at=ts,
        ),
    ]

    payload = build_core_incident_payload(
        incident=incident,
        evidence_rows=rows,
        trace_id="trace-phase2-1",
    )

    assert "core_evidence" not in payload.telemetry_input
    assert "core_evidence" not in payload.code_change_input
    assert "api_key=[REDACTED]" in payload.symptom_summary
    assert len(payload.telemetry_input["snapshot"]["metrics"]) == 1
    assert payload.telemetry_input["snapshot"]["metrics"][0]["value"] == 950.0
    assert len(payload.telemetry_input["snapshot"]["logs"]) == 1
    assert "token=[REDACTED]" in payload.telemetry_input["snapshot"]["logs"][0]["message"]
    assert len(payload.code_change_input["snapshot"]["changes"]) == 1
    assert payload.code_change_input["snapshot"]["changes"][0]["change_id"] == "chg-1"
    assert payload.metadata["core_evidence_count"] == "3"
    assert '"tel-metric-1"' in payload.metadata["core_evidence_refs"]
    assert all(isinstance(v, str) for v in payload.metadata.values())


def test_mapper_handles_empty_evidence_and_cross_tenant_rejection() -> None:
    incident = _make_incident()
    empty_payload = build_core_incident_payload(
        incident=incident,
        evidence_rows=[],
        trace_id="trace-empty",
    )
    assert empty_payload.telemetry_input == {}
    assert empty_payload.code_change_input == {}
    assert empty_payload.metadata["core_evidence_count"] == "0"

    foreign_row = CoreEvidenceRow(
        id=uuid4(),
        workspace_id=uuid4(),  # different tenant
        incident_id=incident.id,
        external_evidence_id="foreign-1",
        source_agent="telemetry",
        summary="Foreign tenant row",
        provenance={},
        observed_at=incident.detected_at,
    )
    with pytest.raises(ForbiddenError):
        build_core_incident_payload(
            incident=incident,
            evidence_rows=[foreign_row],
            trace_id="trace-cross-tenant",
        )


def test_diagnosis_hypothesis_accepts_nested_confidence_and_legacy_float() -> None:
    nested = DiagnosisHypothesis.model_validate(
        {
            "rank": 1,
            "title": "Upstream timeout regression",
            "root_cause_summary": "Timeout config change triggered retries.",
            "supporting_evidence_ids": ["tel-1"],
            "contradicting_evidence_ids": [],
            "confidence": {"score": 0.85, "level": "high"},
            "distinction_notes": [],
        }
    )
    assert nested.confidence == 0.85
    assert nested.confidence_level is ConfidenceLevel.HIGH

    legacy = DiagnosisHypothesis.model_validate(
        {
            "rank": 2,
            "title": "Legacy flat shape",
            "confidence": 0.55,
            "confidence_level": "medium",
        }
    )
    assert legacy.confidence == 0.55
    assert legacy.confidence_level is ConfidenceLevel.MEDIUM


def test_confidence_and_token_usage_nullable_compatibility() -> None:
    conf = ConfidenceAssessment.model_validate({"score": 0.8, "level": None})
    assert conf.level is ConfidenceLevel.HIGH

    usage = TokenUsage.model_validate({"input_tokens": 100, "output_tokens": 50})
    assert usage.total_tokens == 150

    empty_usage = TokenUsage.model_validate(
        {"input_tokens": None, "output_tokens": None, "total_tokens": None}
    )
    assert empty_usage.total_tokens is None


def test_backend_default_ai_timeout_exceeds_ai_server_deadline() -> None:
    s = Settings(environment=Environment.DEVELOPMENT)
    assert s.ai_service_timeout_seconds > 45.0
