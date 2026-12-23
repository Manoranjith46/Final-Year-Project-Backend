"""Core-side wire contracts mirroring EV-MASRE AI ``core_adapter.py`` (v1.0).

No AI implementation modules are imported into Core. Compatibility is verified
through strict Pydantic v2 validation and contract compatibility tests.

Mandatory safety invariants preserved verbatim:
- ``approval_required: Literal[True] = True``
- ``remediation_executed: Literal[False] = False``
- ``RecommendedAction.requires_human_approval: Literal[True] = True``
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1.0"
SUPPORTED_CONTRACT_VERSIONS = frozenset({CONTRACT_VERSION})

CANONICAL_AGENT_IDS: tuple[str, ...] = (
    "telemetry",
    "code_change",
    "knowledge",
    "diagnosis",
    "verification",
)


class AgentStatus(StrEnum):
    """Per-agent status matching AI ``AgentStatus``."""

    SUCCESS = "success"
    PARTIAL = "partial"
    NO_DATA = "no_data"
    TIMED_OUT = "timed_out"
    FAILED = "failed"
    SKIPPED = "skipped"


class VerificationVerdict(StrEnum):
    """Verification outcomes matching AI ``VerificationVerdict``."""

    VERIFIED = "verified"
    PARTIALLY_VERIFIED = "partially_verified"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


class ConfidenceLevel(StrEnum):
    """Confidence tiers matching AI ``ConfidenceLevel``."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class RiskLevel(StrEnum):
    """Risk classification for AI-recommended advisory actions."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TimeWindow(BaseModel):
    """Bounded time interval requiring ``end > start`` and matching tz awareness."""

    model_config = ConfigDict(extra="forbid")

    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _check_window(self) -> TimeWindow:
        if (self.start.tzinfo is None) != (self.end.tzinfo is None):
            raise ValueError("TimeWindow start and end must both be tz-aware or both naive.")
        if self.end <= self.start:
            raise ValueError("TimeWindow end must be strictly greater than start.")
        return self


class ConfidenceAssessment(BaseModel):
    """Calibrated confidence metadata returned by the AI Verification Agent."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    score: float = Field(..., ge=0.0, le=1.0)
    level: ConfidenceLevel = ConfidenceLevel.UNKNOWN
    uncertainty_factors: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _derive_missing_level(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("level") is None and "score" in data:
            score = float(data["score"])
            if score >= 0.75:
                level = ConfidenceLevel.HIGH.value
            elif score >= 0.4:
                level = ConfidenceLevel.MEDIUM.value
            elif score > 0.0:
                level = ConfidenceLevel.LOW.value
            else:
                level = ConfidenceLevel.UNKNOWN.value
            return {**data, "level": level}
        return data


class TokenUsage(BaseModel):
    """Aggregated token counts reported by AI service (may include local embeddings)."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _compute_total(self) -> TokenUsage:
        if (
            self.total_tokens is None
            and self.input_tokens is not None
            and self.output_tokens is not None
        ):
            self.total_tokens = self.input_tokens + self.output_tokens
        return self


class AgentError(BaseModel):
    """Normalized, secret-scrubbed AI error descriptor."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    code: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    agent_name: str = Field(..., min_length=1)
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class EvidenceRecord(BaseModel):
    """AI-side evidence record carried inside ``evidence_catalog``.

    Accepts AI v1.0 shapes (``facts: dict[str, Any]``, nested
    ``confidence: ConfidenceAssessment``) as well as legacy flat shapes.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    evidence_id: str = Field(..., min_length=1)
    source_agent: str = Field(..., min_length=1)
    summary: str = Field(default="")
    provenance: dict[str, Any] = Field(default_factory=dict)
    facts: dict[str, Any] | list[str] = Field(default_factory=dict)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="before")
    @classmethod
    def _normalize_nested_confidence(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("confidence"), dict):
            nested = ConfidenceAssessment.model_validate(data["confidence"])
            return {**data, "confidence": nested.score}
        return data


class DiagnosisHypothesis(BaseModel):
    """Ranked root-cause hypothesis produced by the AI Diagnosis Agent.

    Accepts both AI v1.0 nested ``confidence: ConfidenceAssessment`` objects and
    legacy flat ``confidence: float`` + ``confidence_level`` payloads, normalizing
    to ``confidence: float`` and ``confidence_level: ConfidenceLevel``.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    rank: int = Field(default=1, ge=1)
    title: str = Field(..., min_length=1)
    root_cause_summary: str = Field(default="")
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence_level: ConfidenceLevel = ConfidenceLevel.UNKNOWN
    distinction_notes: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_nested_confidence(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("confidence"), dict):
            nested = ConfidenceAssessment.model_validate(data["confidence"])
            return {
                **data,
                "confidence": nested.score,
                "confidence_level": data.get("confidence_level") or nested.level.value,
            }
        return data


class RecommendedAction(BaseModel):
    """Advisory-only recommended action requiring mandatory human approval."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    action_type: str = Field(..., min_length=1)
    target_service: str = Field(default="")
    description: str = Field(default="")
    risk_level: RiskLevel = RiskLevel.MEDIUM
    parameters: dict[str, Any] = Field(default_factory=dict)
    requires_human_approval: Literal[True] = True


class ExecutionSpanRecord(BaseModel):
    """Per-stage execution span returned inside ``trace_summary``."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    agent_name: str = Field(..., min_length=1)
    status: AgentStatus
    duration_ms: float | None = Field(default=None, ge=0.0)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    model_provider: str | None = None
    model_name: str | None = None
    warnings: list[str] = Field(default_factory=list)


class CoreIncidentPayload(BaseModel):
    """Strict mirror of AI ``CoreIncidentPayload`` (``extra="forbid"``)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    incident_id: str = Field(..., min_length=1)
    trace_id: str | None = Field(default=None, min_length=1)
    service_names: list[str] = Field(..., min_length=1)
    incident_window: TimeWindow
    baseline_window: TimeWindow
    symptom_summary: str = Field(..., min_length=1)
    telemetry_input: dict[str, Any] = Field(default_factory=dict)
    code_change_input: dict[str, Any] = Field(default_factory=dict)
    knowledge_input: dict[str, Any] | None = None
    investigation_timeout_seconds: float = Field(default=45.0, gt=0.0, le=3600.0)
    max_refinement_retries: int = Field(default=1, ge=0, le=1)
    enable_verification_llm: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)


class CoreInvestigationResponse(BaseModel):
    """Strict advisory-only mirror of AI ``CoreInvestigationResponse``."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    incident_id: str = Field(..., min_length=1)
    trace_id: str = Field(..., min_length=1)
    investigation_status: Literal["completed", "partial", "inconclusive", "failed"]
    verification_verdict: VerificationVerdict
    calibrated_confidence: ConfidenceAssessment
    summary: str = Field(..., min_length=1)
    hypotheses: list[DiagnosisHypothesis] = Field(default_factory=list)
    recommended_actions: list[RecommendedAction] = Field(default_factory=list)
    evidence_catalog: dict[str, EvidenceRecord] = Field(default_factory=dict)
    stage_statuses: dict[str, AgentStatus] = Field(default_factory=dict)
    refinement_attempts: int = Field(default=0, ge=0, le=1)
    approval_required: Literal[True] = True
    remediation_executed: Literal[False] = False
    warnings: list[str] = Field(default_factory=list)
    errors: list[AgentError] = Field(default_factory=list)
    trace_summary: list[ExecutionSpanRecord] = Field(default_factory=list)
    total_duration_ms: float = Field(..., ge=0.0)
    total_usage: TokenUsage | None = None


__all__ = [
    "CANONICAL_AGENT_IDS",
    "CONTRACT_VERSION",
    "SUPPORTED_CONTRACT_VERSIONS",
    "AgentError",
    "AgentStatus",
    "ConfidenceAssessment",
    "ConfidenceLevel",
    "CoreIncidentPayload",
    "CoreInvestigationResponse",
    "DiagnosisHypothesis",
    "EvidenceRecord",
    "ExecutionSpanRecord",
    "RecommendedAction",
    "RiskLevel",
    "TimeWindow",
    "TokenUsage",
    "VerificationVerdict",
]
