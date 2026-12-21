"""Unit & contract compatibility tests for Phase 8 AI–Core contracts, gateway, mapper, validator."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from ev_masre_core.ai_integration.contracts import (
    AgentStatus,
    ConfidenceAssessment,
    ConfidenceLevel,
    CoreIncidentPayload,
    CoreInvestigationResponse,
    DiagnosisHypothesis,
    EvidenceRecord,
    RecommendedAction,
    TimeWindow,
    TokenUsage,
    VerificationVerdict,
)
from ev_masre_core.ai_integration.gateway import AIGatewayError, HttpAIGateway
from ev_masre_core.ai_integration.mapper import (
    build_core_incident_payload,
    redact_sensitive_text,
)
from ev_masre_core.ai_integration.validator import validate_investigation_response
from ev_masre_core.config.settings import Environment, Settings
from ev_masre_core.persistence.models.incidents import EvidenceRecord as CoreEvidenceRow
from ev_masre_core.persistence.models.incidents import Incident
from ev_masre_core.shared.errors import DependencyUnavailableError, ForbiddenError


def _valid_response_dict(incident_id: str, trace_id: str) -> dict[str, Any]:
    return {
        "incident_id": incident_id,
        "trace_id": trace_id,
        "investigation_status": "completed",
        "verification_verdict": "verified",
        "calibrated_confidence": {"score": 0.85, "level": "high"},
        "summary": "DB connection pool exhausted after deploy.",
        "hypotheses": [
            {
                "rank": 1,
                "title": "Pool timeout regression",
                "root_cause_summary": "Pool size reduced in config.",
                "supporting_evidence_ids": ["tel-1", "rag-1"],
                "contradicting_evidence_ids": [],
                "confidence": 0.85,
                "confidence_level": "high",
            }
        ],
        "recommended_actions": [
            {
                "action_type": "rollback_config",
                "target_service": "checkout-api",
                "description": "Restore previous DB pool size.",
                "risk_level": "medium",
                "parameters": {"pool_size": 20},
                "requires_human_approval": True,
            }
        ],
        "evidence_catalog": {
            "tel-1": {"evidence_id": "tel-1", "source_agent": "telemetry", "summary": "spike"},
            "rag-1": {"evidence_id": "rag-1", "source_agent": "knowledge", "summary": "runbook"},
        },
        "stage_statuses": {
            "telemetry": "success",
            "code_change": "no_data",
            "knowledge": "success",
            "diagnosis": "success",
            "verification": "success",
        },
        "refinement_attempts": 0,
        "approval_required": True,
        "remediation_executed": False,
        "warnings": [],
        "errors": [],
        "trace_summary": [],
        "total_duration_ms": 124.5,
        "total_usage": {"input_tokens": 1200, "output_tokens": 350, "total_tokens": 1550},
    }


def _sample_payload(incident_id: str = "inc-1", trace_id: str = "trace-1") -> CoreIncidentPayload:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    return CoreIncidentPayload(
        incident_id=incident_id,
        trace_id=trace_id,
        service_names=["checkout-api"],
        incident_window=TimeWindow(start=now - timedelta(minutes=15), end=now),
        baseline_window=TimeWindow(
            start=now - timedelta(minutes=30), end=now - timedelta(minutes=15)
        ),
        symptom_summary="High latency on checkout-api",
    )


def test_contracts_safety_invariants_and_strict_validation() -> None:
    payload = _sample_payload()
    assert payload.service_names == ["checkout-api"]

    # Invalid TimeWindow rejected.
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    with pytest.raises(ValidationError):
        TimeWindow(start=now, end=now - timedelta(minutes=1))
    with pytest.raises(ValidationError):
        TimeWindow(start=now.replace(tzinfo=None), end=now)

    # Extra fields rejected on payload & response.
    with pytest.raises(ValidationError):
        CoreIncidentPayload.model_validate({**payload.model_dump(), "extra_key": "nope"})

    resp_dict = _valid_response_dict("inc-1", "trace-1")
    parsed = CoreInvestigationResponse.model_validate(resp_dict)
    assert parsed.approval_required is True
    assert parsed.remediation_executed is False
    assert parsed.recommended_actions[0].requires_human_approval is True

    # Safety invariant violations MUST fail validation.
    with pytest.raises(ValidationError):
        CoreInvestigationResponse.model_validate({**resp_dict, "approval_required": False})
    with pytest.raises(ValidationError):
        CoreInvestigationResponse.model_validate({**resp_dict, "remediation_executed": True})
    bad_action = dict(resp_dict["recommended_actions"][0])
    bad_action["requires_human_approval"] = False
    with pytest.raises(ValidationError):
        CoreInvestigationResponse.model_validate({**resp_dict, "recommended_actions": [bad_action]})


async def test_http_ai_gateway_success_and_error_modes() -> None:
    seen_headers: dict[str, str] = {}

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        if request.url.path == "/internal/v1/health":
            return httpx.Response(200, json={"status": "healthy"})
        if request.url.path == "/internal/v1/readiness":
            return httpx.Response(200, json={"status": "ready"})
        return httpx.Response(
            200,
            json=_valid_response_dict("inc-1", "trace-1"),
            headers={"X-Contract-Version": "1.0"},
        )

    gw = HttpAIGateway(
        base_url="http://ai-internal:8100",
        service_token="svc-secret-token",
        transport=httpx.MockTransport(_ok_handler),
    )
    try:
        res = await gw.investigate(
            _sample_payload(), correlation_id="corr-1", idempotency_key="idem-1"
        )
        assert res.response.approval_required is True
        assert res.contract_version == "1.0"
        assert seen_headers.get("authorization") == "Bearer svc-secret-token"
        assert seen_headers.get("x-correlation-id") == "corr-1"
        assert seen_headers.get("idempotency-key") == "idem-1"
        assert await gw.check_health() == {"status": "healthy"}
        assert await gw.check_readiness() == {"status": "ready"}
    finally:
        await gw.aclose()

    # Invalid URL rejected.
    with pytest.raises(ValueError, match="http:// or https://"):
        HttpAIGateway(base_url="ftp://bad", service_token="t")

    # from_settings returns None when unset.
    assert HttpAIGateway.from_settings(Settings(environment=Environment.TEST)) is None

    # Timeout marked ambiguous=True.
    def _timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    gw_to = HttpAIGateway(
        base_url="http://ai-internal:8100",
        service_token="t",
        transport=httpx.MockTransport(_timeout_handler),
    )
    with pytest.raises(AIGatewayError) as exc_info:
        await gw_to.investigate(_sample_payload(), correlation_id="c", idempotency_key="i")
    assert exc_info.value.ambiguous is True
    assert exc_info.value.retryable is False
    await gw_to.aclose()

    # Connection error maps to DependencyUnavailableError.
    def _conn_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    gw_down = HttpAIGateway(
        base_url="http://ai-internal:8100",
        service_token="t",
        transport=httpx.MockTransport(_conn_handler),
    )
    with pytest.raises(DependencyUnavailableError):
        await gw_down.investigate(_sample_payload(), correlation_id="c", idempotency_key="i")
    with pytest.raises(DependencyUnavailableError):
        await gw_down.check_health()
    await gw_down.aclose()

    # Status codes: 401, 429, 500, 422, invalid schema, oversized.
    for code, expected_code, expected_retry in [
        (401, "ai_auth_failed", False),
        (429, "ai_rate_limited", True),
        (500, "ai_service_5xx", True),
        (422, "ai_request_rejected", False),
    ]:
        gw_err = HttpAIGateway(
            base_url="http://ai-internal:8100",
            service_token="t",
            transport=httpx.MockTransport(lambda _r, c=code: httpx.Response(c, json={})),
        )
        with pytest.raises(AIGatewayError) as err:
            await gw_err.investigate(_sample_payload(), correlation_id="c", idempotency_key="i")
        assert err.value.code == expected_code
        assert err.value.retryable is expected_retry
        await gw_err.aclose()

    gw_bad = HttpAIGateway(
        base_url="http://ai-internal:8100",
        service_token="t",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, content=json.dumps({"bad": True}).encode())
        ),
    )
    with pytest.raises(AIGatewayError) as bad_err:
        await gw_bad.investigate(_sample_payload(), correlation_id="c", idempotency_key="i")
    assert bad_err.value.code == "ai_invalid_response"
    await gw_bad.aclose()

    gw_big = HttpAIGateway(
        base_url="http://ai-internal:8100",
        service_token="t",
        max_response_bytes=1024,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"x" * 2048)),
    )
    with pytest.raises(AIGatewayError) as big_err:
        await gw_big.investigate(_sample_payload(), correlation_id="c", idempotency_key="i")
    assert big_err.value.code == "ai_response_too_large"
    await gw_big.aclose()


def test_mapper_redaction_and_cross_tenant_rejection() -> None:
    assert "REDACTED" in redact_sensitive_text("password=supersecret token=abc")
    ws_id = uuid4()
    inc = Incident(
        id=uuid4(),
        workspace_id=ws_id,
        project_id=uuid4(),
        service_names=["checkout-api"],
        severity="high",
        status="open",
        title="Latency spike",
        symptom_summary="Alert fired with api_key=sk-live-secret123",
        correlation_id="c-1",
        detected_at=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
    )
    ev_ok = CoreEvidenceRow(
        id=uuid4(),
        workspace_id=ws_id,
        incident_id=inc.id,
        external_evidence_id="tel-1",
        source_agent="telemetry",
        category="metric",
        title="p99",
        summary="bearer=jwt-secret latency high",
        provenance={"api_token": "raw-token", "source": "prometheus"},
    )
    ev_change = CoreEvidenceRow(
        id=uuid4(),
        workspace_id=ws_id,
        incident_id=inc.id,
        external_evidence_id="chg-1",
        source_agent="code_change",
        category="commit",
        title="deploy",
        summary="updated pool",
        provenance={"nested": {"secret": "hide-me"}},
    )
    payload = build_core_incident_payload(
        incident=inc, evidence_rows=[ev_ok, ev_change], trace_id="t-1"
    )
    assert "sk-live-secret123" not in payload.symptom_summary
    assert "raw-token" not in str(payload.telemetry_input)
    assert "hide-me" not in str(payload.code_change_input)

    ev_other_ws = CoreEvidenceRow(
        id=uuid4(),
        workspace_id=uuid4(),
        incident_id=inc.id,
        external_evidence_id="x",
        source_agent="telemetry",
        category="metric",
        title="x",
        summary="x",
    )
    with pytest.raises(ForbiddenError):
        build_core_incident_payload(incident=inc, evidence_rows=[ev_other_ws], trace_id="t-1")


def test_response_validator_citations_and_mismatches() -> None:
    resp = CoreInvestigationResponse.model_validate(_valid_response_dict("inc-1", "trace-1"))
    ok = validate_investigation_response(
        resp,
        expected_incident_id="inc-1",
        expected_trace_id="trace-1",
        contract_version="1.0",
        authorized_core_evidence_ids=frozenset({"tel-1"}),
    )
    assert ok.valid is True
    assert ok.reconciled_citation_count == 2

    bad = CoreInvestigationResponse(
        incident_id="wrong-inc",
        trace_id="wrong-trace",
        investigation_status="completed",
        verification_verdict=VerificationVerdict.VERIFIED,
        calibrated_confidence=ConfidenceAssessment(score=0.5, level=ConfidenceLevel.MEDIUM),
        summary="Summary",
        hypotheses=[
            DiagnosisHypothesis(
                rank=1,
                title="H1",
                supporting_evidence_ids=["fabricated-id-999"],
            )
        ],
        recommended_actions=[RecommendedAction(action_type="noop")],
        evidence_catalog={},
        stage_statuses={"telemetry": AgentStatus.NO_DATA},
        total_duration_ms=10.0,
        total_usage=TokenUsage(input_tokens=0, output_tokens=0, total_tokens=0),
    )
    res_bad = validate_investigation_response(
        bad,
        expected_incident_id="inc-1",
        expected_trace_id="trace-1",
        contract_version="99.0",
        authorized_core_evidence_ids=frozenset(),
    )
    assert res_bad.valid is False
    assert "fabricated_or_unverified_citations:1" in res_bad.errors
    assert "unsupported_contract_version:99.0" in res_bad.errors
    assert "incident_id_mismatch" in res_bad.errors
    assert "trace_id_mismatch" in res_bad.errors
    assert "completed_with_empty_evidence_catalog" in res_bad.warnings
    assert EvidenceRecord(evidence_id="e1", source_agent="telemetry").evidence_id == "e1"
