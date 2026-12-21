"""Strict validation and citation reconciliation for AI investigation responses."""

from __future__ import annotations

from dataclasses import dataclass, field

from ev_masre_core.ai_integration.contracts import (
    SUPPORTED_CONTRACT_VERSIONS,
    CoreInvestigationResponse,
)


@dataclass(frozen=True, slots=True)
class ResponseValidationResult:
    """Outcome of validating an AI response against Core authority and safety rules."""

    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    reconciled_citation_count: int = 0
    unverified_citations: list[str] = field(default_factory=list)


def validate_investigation_response(
    response: CoreInvestigationResponse,
    *,
    expected_incident_id: str,
    expected_trace_id: str,
    contract_version: str,
    authorized_core_evidence_ids: frozenset[str],
) -> ResponseValidationResult:
    """Validate identity, contract version, safety invariants, and evidence citations.

    Allows citations referencing either:
    - Authorized Core evidence IDs passed in the snapshot, OR
    - AI-owned knowledge/RAG citations present inside ``response.evidence_catalog``
      with ``source_agent == "knowledge"``.

    Flags fabricated citations that exist in neither authorized Core evidence nor
    the returned evidence catalog.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if contract_version not in SUPPORTED_CONTRACT_VERSIONS:
        errors.append(f"unsupported_contract_version:{contract_version}")

    if response.incident_id != expected_incident_id:
        errors.append("incident_id_mismatch")
    if response.trace_id != expected_trace_id:
        errors.append("trace_id_mismatch")

    # Explicit runtime guard reinforcing Pydantic Literal invariants.
    if response.approval_required is not True:
        errors.append("safety_violation:approval_required_must_be_true")
    if response.remediation_executed is not False:
        errors.append("safety_violation:remediation_executed_must_be_false")
    for idx, action in enumerate(response.recommended_actions):
        if action.requires_human_approval is not True:
            errors.append(f"safety_violation:action_{idx}_missing_human_approval")

    ai_knowledge_ids = {
        ev_id for ev_id, rec in response.evidence_catalog.items() if rec.source_agent == "knowledge"
    }
    valid_ids = authorized_core_evidence_ids | ai_knowledge_ids | set(response.evidence_catalog)

    reconciled = 0
    unverified: list[str] = []
    for hyp in response.hypotheses:
        for cid in (*hyp.supporting_evidence_ids, *hyp.contradicting_evidence_ids):
            if cid in valid_ids:
                reconciled += 1
            else:
                unverified.append(cid)

    if unverified:
        errors.append(f"fabricated_or_unverified_citations:{len(unverified)}")

    if not response.evidence_catalog and response.investigation_status == "completed":
        warnings.append("completed_with_empty_evidence_catalog")

    return ResponseValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        reconciled_citation_count=reconciled,
        unverified_citations=unverified,
    )


__all__ = ["ResponseValidationResult", "validate_investigation_response"]
