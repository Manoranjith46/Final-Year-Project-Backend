"""Unit tests for normalization, detection, deduplication, state machine, and webhooks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ev_masre_core.incidents.deduplication import compute_dedup_key
from ev_masre_core.incidents.detection import (
    DetectionEngine,
    DetectionOutcome,
    DetectionRule,
)
from ev_masre_core.incidents.state_machine import validate_transition
from ev_masre_core.observability.normalization import NormalizedObservation, ensure_utc
from ev_masre_core.shared.errors import ConflictError, UnauthorizedError
from ev_masre_core.telemetry.webhooks import compute_webhook_signature, verify_webhook_signature


def test_normalization_utc_and_secret_scrubbing() -> None:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    assert ensure_utc(now) == now
    with pytest.raises(ValueError, match="timezone-aware"):
        ensure_utc(datetime(2026, 12, 20, 12, 0))  # noqa: DTZ001

    obs = NormalizedObservation(
        observation_type="log",
        source_provider="loki",
        workspace_id=uuid4(),
        service="checkout-api",
        observed_at=now,
        source_ref="loki:1",
        message="error connecting password=LeakMe",
    )
    scrubbed = obs.scrubbed()
    assert scrubbed.message is not None
    assert "LeakMe" not in scrubbed.message
    assert "[REDACTED]" in scrubbed.message


def test_deterministic_detection_engine_all_rule_types() -> None:
    engine = DetectionEngine()
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    ws_id = uuid4()
    metric_obs = [
        NormalizedObservation(
            observation_type="metric",
            source_provider="prometheus",
            workspace_id=ws_id,
            service="checkout-api",
            observed_at=now,
            source_ref="prom:1",
            metric_name="latency_ms",
            metric_value=1450.0,
        )
    ]
    rule_high = DetectionRule(
        rule_id="r1",
        rule_type="metric_threshold",
        metric_name="latency_ms",
        operator="gt",
        threshold=500.0,
        unit="ms",
        severity="high",
    )
    res_breach = engine.evaluate_rule(rule_high, metric_obs, evaluated_at=now)
    assert res_breach.outcome is DetectionOutcome.BREACHED
    assert res_breach.observed_value == 1450.0

    # Insufficient data is NEVER reported as normal/healthy.
    rule_min = rule_high.model_copy(update={"min_samples": 3})
    assert engine.evaluate_rule(rule_min, metric_obs, evaluated_at=now).outcome is (
        DetectionOutcome.INSUFFICIENT_DATA
    )

    # Normal threshold check.
    rule_ok = rule_high.model_copy(update={"threshold": 2000.0})
    assert engine.evaluate_rule(rule_ok, metric_obs, evaluated_at=now).outcome is (
        DetectionOutcome.NORMAL
    )

    # Log pattern rule + invalid regex handling.
    log_obs = [
        NormalizedObservation(
            observation_type="log",
            source_provider="loki",
            workspace_id=ws_id,
            service="checkout-api",
            observed_at=now,
            source_ref="loki:1",
            message="FATAL: connection pool exhausted",
        )
    ]
    log_rule = DetectionRule(rule_id="r2", rule_type="log_pattern", pattern="pool exhausted")
    assert engine.evaluate_rule(log_rule, log_obs, evaluated_at=now).outcome is (
        DetectionOutcome.BREACHED
    )
    bad_regex = DetectionRule(rule_id="r3", rule_type="log_pattern", pattern="[unclosed")
    assert engine.evaluate_rule(bad_regex, log_obs, evaluated_at=now).outcome is (
        DetectionOutcome.EVALUATION_FAILED
    )

    # Service unavailable rule.
    down_obs = [
        NormalizedObservation(
            observation_type="health",
            source_provider="prometheus",
            workspace_id=ws_id,
            service="checkout-api",
            observed_at=now,
            source_ref="prom:up",
            metric_name="up",
            metric_value=0.0,
        )
    ]
    down_rule = DetectionRule(rule_id="r4", rule_type="service_unavailable")
    assert engine.evaluate_rule(down_rule, down_obs, evaluated_at=now).outcome is (
        DetectionOutcome.BREACHED
    )


def test_dedup_key_stability_and_isolation() -> None:
    ws_a, ws_b, proj, integ = uuid4(), uuid4(), uuid4(), uuid4()
    k1 = compute_dedup_key(
        workspace_id=ws_a,
        project_id=proj,
        service_name="Checkout-API",
        source_integration_id=integ,
        fingerprint="latency-spike",
    )
    k2 = compute_dedup_key(
        workspace_id=ws_a,
        project_id=proj,
        service_name="checkout-api",
        source_integration_id=integ,
        fingerprint="LATENCY-SPIKE",
    )
    k_other_ws = compute_dedup_key(
        workspace_id=ws_b,
        project_id=proj,
        service_name="checkout-api",
        source_integration_id=integ,
        fingerprint="latency-spike",
    )
    assert k1 == k2
    assert k1 != k_other_ws
    assert len(k1) == 64


def test_incident_state_machine_and_webhook_signatures() -> None:
    validate_transition("open", "monitoring")
    validate_transition("open", "resolved")
    validate_transition("resolved", "open")
    with pytest.raises(ConflictError):
        validate_transition("resolved", "remediating")
    with pytest.raises(ConflictError):
        validate_transition("open", "verifying_recovery")

    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    raw = b'{"event":"alert"}'
    ts = str(int(now.timestamp()))
    sig = compute_webhook_signature("wh-secret", ts, raw)
    verify_webhook_signature(
        secret="wh-secret",
        signature_header=sig,
        timestamp_header=ts,
        raw_body=raw,
        now=now,
    )
    with pytest.raises(UnauthorizedError, match="signature"):
        verify_webhook_signature(
            secret="wh-secret",
            signature_header="sha256=bad",
            timestamp_header=ts,
            raw_body=raw,
            now=now,
        )
    stale_ts = str(int((now - timedelta(minutes=15)).timestamp()))
    stale_sig = compute_webhook_signature("wh-secret", stale_ts, raw)
    with pytest.raises(UnauthorizedError, match="replay"):
        verify_webhook_signature(
            secret="wh-secret",
            signature_header=stale_sig,
            timestamp_header=stale_ts,
            raw_body=raw,
            now=now,
        )
    with pytest.raises(UnauthorizedError, match="required"):
        verify_webhook_signature(
            secret="wh-secret",
            signature_header=None,
            timestamp_header=ts,
            raw_body=raw,
            now=now,
        )
