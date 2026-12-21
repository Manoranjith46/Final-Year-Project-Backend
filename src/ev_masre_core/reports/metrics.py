"""Pure operational metrics calculator distinguishing missing vs. zero measurements."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


def _diff_ms(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds() * 1000.0
    return round(delta, 2) if delta >= 0 else None


@dataclass(frozen=True, slots=True)
class OperationalMetrics:
    """Calculated metrics derived strictly from actual persisted workflow records."""

    detection_to_resolution_ms: float | None
    ai_workflow_latency_ms: float | None
    approval_wait_ms: float | None
    total_input_tokens: int | None
    total_output_tokens: int | None
    total_tokens: int | None
    investigation_count: int
    policy_denial_count: int
    approval_approved_count: int
    approval_rejected_count: int
    remediation_succeeded_count: int
    remediation_failed_count: int
    recovery_passed_count: int
    recovery_failed_count: int
    report_ready_count: int
    report_failed_count: int
    measurement_source: str  # "fixture" | "synthetic" | "sandbox" | "live"


def calculate_incident_metrics(
    *,
    detected_at: datetime | None,
    resolved_at: datetime | None,
    investigation_duration_ms: float | None,
    token_usage: dict[str, Any] | None,
    approval_requested_at: datetime | None = None,
    approval_decided_at: datetime | None = None,
    policy_denial_count: int = 0,
    approval_approved_count: int = 0,
    approval_rejected_count: int = 0,
    remediation_succeeded_count: int = 0,
    remediation_failed_count: int = 0,
    recovery_passed_count: int = 0,
    recovery_failed_count: int = 0,
    report_ready_count: int = 0,
    report_failed_count: int = 0,
    measurement_source: str = "live",
) -> OperationalMetrics:
    """Compute operational metrics without conflating approval wait with AI latency.

    Never fabricates missing values: unavailable timings/tokens remain ``None``.
    """
    in_tok = (
        int(token_usage["input_tokens"])
        if isinstance(token_usage, dict) and token_usage.get("input_tokens") is not None
        else None
    )
    out_tok = (
        int(token_usage["output_tokens"])
        if isinstance(token_usage, dict) and token_usage.get("output_tokens") is not None
        else None
    )
    tot_tok = (
        int(token_usage["total_tokens"])
        if isinstance(token_usage, dict) and token_usage.get("total_tokens") is not None
        else None
    )
    return OperationalMetrics(
        detection_to_resolution_ms=_diff_ms(detected_at, resolved_at),
        ai_workflow_latency_ms=(
            round(float(investigation_duration_ms), 2)
            if investigation_duration_ms is not None
            else None
        ),
        approval_wait_ms=_diff_ms(approval_requested_at, approval_decided_at),
        total_input_tokens=in_tok,
        total_output_tokens=out_tok,
        total_tokens=tot_tok,
        investigation_count=1 if investigation_duration_ms is not None else 0,
        policy_denial_count=policy_denial_count,
        approval_approved_count=approval_approved_count,
        approval_rejected_count=approval_rejected_count,
        remediation_succeeded_count=remediation_succeeded_count,
        remediation_failed_count=remediation_failed_count,
        recovery_passed_count=recovery_passed_count,
        recovery_failed_count=recovery_failed_count,
        report_ready_count=report_ready_count,
        report_failed_count=report_failed_count,
        measurement_source=measurement_source,
    )


__all__ = ["OperationalMetrics", "calculate_incident_metrics"]
