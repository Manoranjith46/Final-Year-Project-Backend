"""Deterministic rule-based incident detection engine (independent of ML/LLM)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ev_masre_core.observability.normalization import NormalizedObservation


class DetectionOutcome(StrEnum):
    """Explicit outcome separating insufficient/invalid data from healthy status."""

    NORMAL = "normal"
    BREACHED = "breached"
    INSUFFICIENT_DATA = "insufficient_data"
    INVALID_DATA = "invalid_data"
    EVALUATION_FAILED = "evaluation_failed"


class DetectionRule(BaseModel):
    """Configurable threshold or log-pattern rule (no hardcoded global thresholds)."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(..., min_length=1, max_length=128)
    rule_version: str = "1.0"
    rule_type: Literal["metric_threshold", "log_pattern", "service_unavailable"] = (
        "metric_threshold"
    )
    metric_name: str | None = None
    operator: Literal["gt", "gte", "lt", "lte"] = "gt"
    threshold: float | None = None
    unit: str | None = None
    pattern: str | None = None
    min_samples: int = Field(default=1, ge=1, le=10000)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    cooldown_seconds: int = Field(default=300, ge=0, le=86400)


class DetectionResult(BaseModel):
    """Explainable outcome of evaluating one rule against normalized observations."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    rule_version: str
    outcome: DetectionOutcome
    severity: str
    sample_count: int = 0
    observed_value: float | None = None
    threshold_value: float | None = None
    unit: str | None = None
    explanation: str
    evaluated_at: datetime


def _compare(value: float, operator: str, threshold: float) -> bool:
    if operator == "gt":
        return value > threshold
    if operator == "gte":
        return value >= threshold
    if operator == "lt":
        return value < threshold
    return value <= threshold


class DetectionEngine:
    """Evaluates deterministic rules over normalized observations."""

    def evaluate_rule(
        self,
        rule: DetectionRule,
        observations: Sequence[NormalizedObservation],
        *,
        evaluated_at: datetime,
    ) -> DetectionResult:
        """Evaluate a single deterministic rule without fabricating missing data."""
        if rule.rule_type == "metric_threshold":
            if rule.metric_name is None or rule.threshold is None:
                return DetectionResult(
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    outcome=DetectionOutcome.INVALID_DATA,
                    severity=rule.severity,
                    explanation="Metric threshold rule requires metric_name and threshold.",
                    evaluated_at=evaluated_at,
                )
            values = [
                obs.metric_value
                for obs in observations
                if obs.metric_name == rule.metric_name and obs.metric_value is not None
            ]
            if len(values) < rule.min_samples:
                return DetectionResult(
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    outcome=DetectionOutcome.INSUFFICIENT_DATA,
                    severity=rule.severity,
                    sample_count=len(values),
                    threshold_value=rule.threshold,
                    unit=rule.unit,
                    explanation=(
                        f"Collected {len(values)} samples for '{rule.metric_name}', "
                        f"requires at least {rule.min_samples}."
                    ),
                    evaluated_at=evaluated_at,
                )
            latest_val = values[-1]
            breached = _compare(latest_val, rule.operator, rule.threshold)
            return DetectionResult(
                rule_id=rule.rule_id,
                rule_version=rule.rule_version,
                outcome=DetectionOutcome.BREACHED if breached else DetectionOutcome.NORMAL,
                severity=rule.severity,
                sample_count=len(values),
                observed_value=latest_val,
                threshold_value=rule.threshold,
                unit=rule.unit,
                explanation=(
                    f"{rule.metric_name}={latest_val} {rule.operator} {rule.threshold}"
                    if breached
                    else f"{rule.metric_name}={latest_val} within threshold {rule.threshold}"
                ),
                evaluated_at=evaluated_at,
            )

        if rule.rule_type == "log_pattern":
            if not rule.pattern:
                return DetectionResult(
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    outcome=DetectionOutcome.INVALID_DATA,
                    severity=rule.severity,
                    explanation="Log pattern rule requires a regex pattern.",
                    evaluated_at=evaluated_at,
                )
            try:
                regex = re.compile(rule.pattern, re.IGNORECASE)
            except re.error:
                return DetectionResult(
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    outcome=DetectionOutcome.EVALUATION_FAILED,
                    severity=rule.severity,
                    explanation="Invalid regex pattern in log rule.",
                    evaluated_at=evaluated_at,
                )
            log_msgs = [obs.message for obs in observations if obs.message is not None]
            if not log_msgs:
                return DetectionResult(
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    outcome=DetectionOutcome.INSUFFICIENT_DATA,
                    severity=rule.severity,
                    explanation="No log observations available to evaluate.",
                    evaluated_at=evaluated_at,
                )
            matches = sum(1 for msg in log_msgs if regex.search(msg))
            breached = matches >= rule.min_samples
            return DetectionResult(
                rule_id=rule.rule_id,
                rule_version=rule.rule_version,
                outcome=DetectionOutcome.BREACHED if breached else DetectionOutcome.NORMAL,
                severity=rule.severity,
                sample_count=matches,
                explanation=f"Matched {matches} log entries (min_samples={rule.min_samples}).",
                evaluated_at=evaluated_at,
            )

        # service_unavailable
        health_vals = [obs.metric_value for obs in observations if obs.metric_value is not None]
        if not health_vals:
            return DetectionResult(
                rule_id=rule.rule_id,
                rule_version=rule.rule_version,
                outcome=DetectionOutcome.INSUFFICIENT_DATA,
                severity=rule.severity,
                explanation="No service availability observations present.",
                evaluated_at=evaluated_at,
            )
        down = health_vals[-1] <= 0.0
        return DetectionResult(
            rule_id=rule.rule_id,
            rule_version=rule.rule_version,
            outcome=DetectionOutcome.BREACHED if down else DetectionOutcome.NORMAL,
            severity=rule.severity,
            sample_count=len(health_vals),
            observed_value=health_vals[-1],
            explanation="Service reported unavailable." if down else "Service reported available.",
            evaluated_at=evaluated_at,
        )

    def evaluate_all(
        self,
        rules: Sequence[DetectionRule],
        observations: Sequence[NormalizedObservation],
        *,
        evaluated_at: datetime,
    ) -> list[DetectionResult]:
        """Evaluate every configured rule deterministically."""
        return [self.evaluate_rule(rule, observations, evaluated_at=evaluated_at) for rule in rules]
