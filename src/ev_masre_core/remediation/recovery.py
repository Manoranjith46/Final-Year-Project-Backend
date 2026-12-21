"""Deterministic independent recovery verification engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ev_masre_core.persistence.enums import RecoveryCheckStatus


@dataclass(frozen=True, slots=True)
class RecoveryCriteria:
    """Service-specific recovery verification thresholds (no universal hardcoding)."""

    max_error_rate: float = 0.05
    max_latency_ms: float = 500.0
    min_samples: int = 3
    max_sample_age_seconds: int = 120
    required_healthy_ratio: float = 1.0


@dataclass(frozen=True, slots=True)
class TelemetrySample:
    """Fresh post-action telemetry observation with explicit UTC timestamp."""

    observed_at: datetime
    error_rate: float | None = None
    latency_ms: float | None = None
    service_ready: bool | None = None


@dataclass(frozen=True, slots=True)
class RecoveryEvaluation:
    """Independent outcome derived strictly from fresh telemetry evidence."""

    status: RecoveryCheckStatus
    passed_samples: int
    total_fresh_samples: int
    stale_samples_ignored: int
    reasons: list[str] = field(default_factory=list)
    observed_summary: dict[str, Any] = field(default_factory=dict)


def evaluate_recovery_criteria(
    *,
    criteria: RecoveryCriteria,
    samples: list[TelemetrySample],
    now: datetime | None = None,
    deadline_exceeded: bool = False,
) -> RecoveryEvaluation:
    """Evaluate post-action health strictly without treating missing/stale data as healthy."""
    current = now or datetime.now(tz=UTC)
    if deadline_exceeded:
        return RecoveryEvaluation(
            status=RecoveryCheckStatus.FAILED,
            passed_samples=0,
            total_fresh_samples=0,
            stale_samples_ignored=0,
            reasons=["recovery_deadline_exceeded"],
        )

    cutoff = current - timedelta(seconds=max(10, criteria.max_sample_age_seconds))
    fresh = [s for s in samples if s.observed_at >= cutoff]
    stale_count = len(samples) - len(fresh)

    if len(fresh) < max(1, criteria.min_samples):
        reasons = ["insufficient_fresh_telemetry_samples"]
        if stale_count > 0:
            reasons.append(f"stale_samples_ignored:{stale_count}")
        return RecoveryEvaluation(
            status=RecoveryCheckStatus.INCONCLUSIVE,
            passed_samples=0,
            total_fresh_samples=len(fresh),
            stale_samples_ignored=stale_count,
            reasons=reasons,
        )

    passed = 0
    missing_fields = 0
    for sample in fresh:
        if sample.error_rate is None or sample.latency_ms is None or sample.service_ready is None:
            missing_fields += 1
            continue
        if (
            sample.service_ready is True
            and sample.error_rate <= criteria.max_error_rate
            and sample.latency_ms <= criteria.max_latency_ms
        ):
            passed += 1

    if missing_fields == len(fresh):
        return RecoveryEvaluation(
            status=RecoveryCheckStatus.INCONCLUSIVE,
            passed_samples=0,
            total_fresh_samples=len(fresh),
            stale_samples_ignored=stale_count,
            reasons=["missing_required_metric_values"],
        )

    ratio = passed / len(fresh)
    if ratio >= criteria.required_healthy_ratio:
        return RecoveryEvaluation(
            status=RecoveryCheckStatus.PASSED,
            passed_samples=passed,
            total_fresh_samples=len(fresh),
            stale_samples_ignored=stale_count,
            reasons=["sustained_recovery_criteria_met"],
            observed_summary={"healthy_ratio": round(ratio, 3)},
        )

    return RecoveryEvaluation(
        status=RecoveryCheckStatus.FAILED,
        passed_samples=passed,
        total_fresh_samples=len(fresh),
        stale_samples_ignored=stale_count,
        reasons=[f"recovery_ratio_below_threshold:{round(ratio, 3)}"],
        observed_summary={"healthy_ratio": round(ratio, 3)},
    )


__all__ = [
    "RecoveryCriteria",
    "RecoveryEvaluation",
    "TelemetrySample",
    "evaluate_recovery_criteria",
]
