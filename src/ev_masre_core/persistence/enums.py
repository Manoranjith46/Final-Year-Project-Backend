"""State and type enumerations reconciled with Phase 1 docs and AI contracts."""

from __future__ import annotations

from enum import StrEnum


class WorkspaceStatus(StrEnum):
    """Lifecycle state for workspaces."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"


class MembershipStatus(StrEnum):
    """Lifecycle state for workspace membership records."""

    ACTIVE = "active"
    INVITED = "invited"
    REMOVED = "removed"


class IntegrationType(StrEnum):
    """Supported external connector/provider categories."""

    PROMETHEUS = "prometheus"
    LOKI = "loki"
    GITHUB = "github"
    WEBHOOK = "webhook"
    OTLP = "otlp"
    CONTAINER_API = "container_api"


class IntegrationHealthStatus(StrEnum):
    """Observed connectivity state for an external integration."""

    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class WatchStatus(StrEnum):
    """Lifecycle state for monitoring watch sessions."""

    ACTIVE = "active"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"


class IncidentSeverity(StrEnum):
    """Incident severity levels."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class IncidentStatus(StrEnum):
    """Authoritative backend incident state machine values."""

    OPEN = "open"
    INVESTIGATING = "investigating"
    AWAITING_APPROVAL = "awaiting_approval"
    REMEDIATING = "remediating"
    VERIFYING_RECOVERY = "verifying_recovery"
    MONITORING = "monitoring"
    NEEDS_ATTENTION = "needs_attention"
    RESOLVED = "resolved"


class EvidenceSourceAgent(StrEnum):
    """Evidence origin categories matching AI ``EvidenceSourceAgent`` plus manual."""

    TELEMETRY = "telemetry"
    CODE_CHANGE = "code_change"
    KNOWLEDGE = "knowledge"
    MANUAL = "manual"


class InvestigationStatus(StrEnum):
    """Backend investigation lifecycle reconciled with AI ``investigation_status``."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    INCONCLUSIVE = "inconclusive"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentExecutionStatus(StrEnum):
    """Per-agent status values matching AI ``AgentStatus``."""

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
    """Qualitative confidence tiers matching AI ``ConfidenceLevel``."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class RiskLevel(StrEnum):
    """Risk classification for remediation actions."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PolicyDecisionOutcome(StrEnum):
    """Deterministic policy evaluation outcomes."""

    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class PolicyDecisionPhase(StrEnum):
    """When a policy evaluation occurred."""

    PROPOSAL = "proposal"
    PRE_EXECUTION = "pre_execution"


class ApprovalStatus(StrEnum):
    """Human approval request lifecycle states."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ApprovalDecisionValue(StrEnum):
    """Individual human approver decision."""

    APPROVE = "approve"
    REJECT = "reject"


class RemediationStatus(StrEnum):
    """Remediation action lifecycle states."""

    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    VERIFYING_RECOVERY = "verifying_recovery"
    SUCCEEDED = "succeeded"
    BLOCKED_BY_POLICY = "blocked_by_policy"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTION_FAILED = "execution_failed"
    RECOVERY_FAILED = "recovery_failed"
    CANCELLED = "cancelled"


class RecoveryCheckStatus(StrEnum):
    """Post-remediation recovery verification outcomes."""

    PENDING = "pending"
    CHECKING = "checking"
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"


class ReportStatus(StrEnum):
    """Incident report generation states."""

    QUEUED = "queued"
    GENERATING = "generating"
    READY = "ready"
    FAILED = "failed"


class ReportFormat(StrEnum):
    """Supported report export formats."""

    MARKDOWN = "markdown"
    JSON = "json"
    PDF = "pdf"


class OutboxStatus(StrEnum):
    """Transactional outbox publication states."""

    PENDING = "pending"
    PUBLISHED = "published"
    FAILED = "failed"


class JobStatus(StrEnum):
    """Durable background job states."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    RETRYING = "retrying"
    DLQ = "dlq"
    CANCELLED = "cancelled"


class AuditOutcome(StrEnum):
    """Outcome classification for append-only audit events."""

    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"
