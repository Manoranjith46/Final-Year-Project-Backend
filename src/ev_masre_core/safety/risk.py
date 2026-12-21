"""Deterministic risk classification using trusted backend inputs only."""

from __future__ import annotations

RISK_RANK: dict[str, int] = {"low": 1, "medium": 2, "high": 3}
VALID_RISK_LEVELS = frozenset(RISK_RANK.keys())


def classify_action_risk(
    *,
    base_risk_level: str,
    environment: str = "production",
    verification_verdict: str | None = None,
    has_valid_evidence: bool = True,
) -> str:
    """Classify risk deterministically without trusting AI-suggested risk scores.

    Escalates risk by one tier when:
    - Target environment is ``production`` and base risk is ``low``.
    - Verification verdict is ``partially_verified`` or ``inconclusive``.
    - Supporting evidence is missing.
    """
    normalized = base_risk_level.strip().lower()
    if normalized not in VALID_RISK_LEVELS:
        return "high"

    rank = RISK_RANK[normalized]
    if environment.strip().lower() == "production" and rank < 3 and normalized == "low":
        rank += 1
    if verification_verdict in {"partially_verified", "inconclusive", "rejected", None}:
        rank = min(3, rank + 1)
    if not has_valid_evidence:
        rank = 3

    for label, score in RISK_RANK.items():
        if score == rank:
            return label
    return "high"


__all__ = ["RISK_RANK", "VALID_RISK_LEVELS", "classify_action_risk"]
