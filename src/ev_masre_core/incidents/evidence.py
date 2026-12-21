"""Evidence collection, secret scrubbing, and immutable bundle creation service."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from ev_masre_core.observability.logging import scrub_secrets
from ev_masre_core.observability.normalization import NormalizedObservation
from ev_masre_core.persistence.models.incidents import (
    EvidenceBundle,
    EvidenceBundleItem,
    EvidenceRecord,
    Incident,
    IncidentEvent,
)
from ev_masre_core.persistence.unit_of_work import UnitOfWork

MAX_BUNDLE_ITEMS = 200


def _source_agent_for_observation(obs: NormalizedObservation) -> str:
    if obs.source_provider == "github":
        return "code_change"
    if obs.observation_type in {"metric", "log", "alert", "health"}:
        return "telemetry"
    return "manual"


class EvidenceService:
    """Persists provenance-backed evidence records and deterministic bundles."""

    async def create_bundle_from_observations(
        self,
        uow: UnitOfWork,
        *,
        incident: Incident,
        observations: Sequence[NormalizedObservation],
        window_start: datetime | None = None,
        window_end: datetime | None = None,
        collection_failures: Sequence[str] = (),
        bundle_type: str = "stage1",
    ) -> tuple[EvidenceBundle, list[EvidenceRecord]]:
        """Persist bounded, deduplicated, redacted evidence and bundle atomically."""
        now = datetime.now(tz=UTC)
        bounded = list(observations)[:MAX_BUNDLE_ITEMS]
        records: list[EvidenceRecord] = []
        seen_ext_ids: set[str] = set()

        for obs in bounded:
            ext_id = f"{obs.source_provider}:{obs.observation_id}"
            if ext_id in seen_ext_ids:
                continue
            seen_ext_ids.add(ext_id)
            safe_msg = scrub_secrets(obs.message) if obs.message else ""
            summary = safe_msg or f"{obs.observation_type} observation on {obs.service}"
            record = EvidenceRecord(
                id=uuid4(),
                workspace_id=incident.workspace_id,
                incident_id=incident.id,
                external_evidence_id=ext_id,
                source_agent=_source_agent_for_observation(obs),
                category=obs.observation_type,
                title=f"{obs.source_provider} {obs.observation_type} ({obs.service})",
                summary=summary[:2000],
                facts={
                    "metric_name": obs.metric_name,
                    "metric_unit": obs.metric_unit,
                    "metric_value": obs.metric_value,
                    "log_level": obs.log_level,
                    "alert_state": obs.alert_state,
                },
                provenance={
                    "source_system": obs.source_provider,
                    "locator": obs.source_ref,
                    "observed_at": obs.observed_at.isoformat(),
                    "integration_id": str(obs.integration_id) if obs.integration_id else None,
                },
                observed_at=obs.observed_at,
                confidence_score=Decimal("0.800"),
            )
            await uow.evidence.add_record(record)
            records.append(record)

        checksum_src = "|".join(sorted(r.external_evidence_id for r in records)).encode("utf-8")
        bundle = EvidenceBundle(
            id=uuid4(),
            workspace_id=incident.workspace_id,
            incident_id=incident.id,
            bundle_type=bundle_type,
            summary=(
                f"Collected {len(records)} evidence items"
                + (f"; failures={len(collection_failures)}" if collection_failures else "")
            ),
            checksum=hashlib.sha256(checksum_src).hexdigest(),
            window_start=window_start,
            window_end=window_end,
        )
        await uow.evidence.add_bundle(bundle)
        for rec in records:
            await uow.evidence.add_bundle_item(
                EvidenceBundleItem(
                    workspace_id=incident.workspace_id,
                    bundle_id=bundle.id,
                    evidence_record_id=rec.id,
                )
            )

        await uow.incidents.append_event(
            IncidentEvent(
                workspace_id=incident.workspace_id,
                incident_id=incident.id,
                event_type=(
                    "evidence.collection_partial" if collection_failures else "evidence.collected"
                ),
                actor_type="system",
                payload={
                    "bundle_id": str(bundle.id),
                    "evidence_count": len(records),
                    "failures": list(collection_failures),
                },
                occurred_at=now,
            )
        )
        await uow.commit()
        return bundle, records
