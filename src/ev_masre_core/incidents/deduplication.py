"""Deterministic, workspace-scoped incident deduplication fingerprinting."""

from __future__ import annotations

import hashlib
from uuid import UUID


def compute_dedup_key(
    *,
    workspace_id: UUID,
    project_id: UUID,
    service_name: str,
    source_integration_id: UUID | None,
    fingerprint: str,
) -> str:
    """Build a stable SHA-256 deduplication key scoped to workspace & project.

    Excludes mutable fields (timestamps/values) so repeated alerts correlate
    to the same active incident within the configured lifecycle boundary.
    """
    raw = "|".join(
        [
            str(workspace_id),
            str(project_id),
            service_name.strip().lower(),
            str(source_integration_id or "none"),
            fingerprint.strip().lower(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
