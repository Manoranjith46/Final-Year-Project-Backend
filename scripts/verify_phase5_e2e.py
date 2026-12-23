"""Reproducible Phase 5 End-to-End Lifecycle Verification Script.

Exercises the FULL real pipeline against isolated infrastructure:
  - PostgreSQL: ev_masre_test (never mutates ev_masre)
  - Redis: DB 15 (isolated stream namespace `ev:phase5test:jobs`)
  - AI HTTP Service: real FastAPI app on 127.0.0.1:18105 (offline LLM)

Flow:
  Incident + Evidence -> InvestigationService.start_investigation()
    -> PostgreSQL outbox_events + jobs
    -> OutboxDispatcher.dispatch_once() -> Redis Streams (XADD)
    -> AsyncWorker.process_once() (XREADGROUP)
    -> create_ai_investigation_handler()
    -> build_core_incident_payload()
    -> HttpAIGateway.investigate() -> AI FastAPI /internal/v1/investigations
    -> CoreWorkflowAdapter -> 5-Agent Workflow -> CoreInvestigationResponse
    -> validate_investigation_response()
    -> InvestigationService.persist_investigation_result()
    -> PostgreSQL verification (diagnoses, verification_results, agent_execution_runs, audit_events)
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from typing import cast
from urllib.parse import urlsplit
from uuid import uuid4

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ev_masre_core.ai_integration.gateway import HttpAIGateway
from ev_masre_core.ai_integration.service import InvestigationService
from ev_masre_core.ai_integration.worker_handler import create_ai_investigation_handler
from ev_masre_core.persistence.models.identity import (
    Project,
    Role,
    User,
    Workspace,
    WorkspaceMember,
)
from ev_masre_core.persistence.models.incidents import (
    EvidenceRecord as CoreEvidenceRow,
)
from ev_masre_core.persistence.models.incidents import (
    Incident,
)
from ev_masre_core.persistence.models.investigations import (
    AgentExecutionRun,
    Diagnosis,
    Investigation,
    VerificationResult,
)
from ev_masre_core.persistence.models.workflow import AuditEvent, JobRecord
from ev_masre_core.workflows.contracts import JobType
from ev_masre_core.workflows.handlers import JobHandlerRegistry
from ev_masre_core.workflows.outbox import OutboxDispatcher
from ev_masre_core.workflows.streams import (
    RedisStreamsClientProtocol,
    RedisStreamsTransport,
    stream_name_for_env,
)
from ev_masre_core.workflows.worker import AsyncWorker

ENV_NAME = "phase5test"


def _require_safe_test_db(url: str) -> str:
    db_name = urlsplit(url).path.lstrip("/").lower()
    if "test" not in db_name or any(t in db_name for t in ("prod", "staging")):
        raise RuntimeError(f"Refusing to run E2E against non-test DB '{db_name}'.")
    return url


async def main() -> None:
    """Execute the end-to-end investigation lifecycle against isolated test infra."""
    db_url = _require_safe_test_db(os.environ["TEST_DATABASE_URL"])
    redis_url = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
    ai_url = os.environ.get("AI_TEST_SERVICE_URL", "http://127.0.0.1:18105")
    ai_token = os.environ["AI_TEST_SERVICE_TOKEN"]

    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis = Redis.from_url(redis_url, decode_responses=True)
    transport = RedisStreamsTransport(cast(RedisStreamsClientProtocol, redis))
    stream_name = stream_name_for_env(environment=ENV_NAME, base_name="jobs")
    group_name = f"ev-masre-workers-{ENV_NAME}"

    gateway = HttpAIGateway(base_url=ai_url, service_token=ai_token, timeout_seconds=60.0)
    service = InvestigationService(environment=ENV_NAME)

    now = datetime.now(tz=UTC)
    corr_id = f"corr-p5-e2e-{uuid4().hex[:8]}"
    run_tag = uuid4().hex[:8]

    try:
        # 1. Seed isolated user, workspace, project, incident, and evidence in ev_masre_test.
        async with session_factory() as session:
            role = (
                await session.execute(select(Role).where(Role.name == "admin"))
            ).scalar_one_or_none()
            if role is None:
                role = Role(id=uuid4(), name="admin", description="Test admin role")
                session.add(role)
                await session.flush()

            user = User(
                id=uuid4(),
                email=f"p5-e2e-{run_tag}@example.com",
                password_hash="argon2id$placeholder-not-used-for-login-check",  # noqa: S106
                full_name="Phase 5 E2E User",
                is_active=True,
            )
            ws = Workspace(
                id=uuid4(),
                name=f"P5 E2E Workspace {run_tag}",
                slug=f"p5-e2e-{run_tag}",
                status="active",
                created_by=user.id,
            )
            session.add_all([user, ws])
            await session.flush()

            member = WorkspaceMember(
                id=uuid4(),
                workspace_id=ws.id,
                user_id=user.id,
                role_id=role.id,
                status="active",
            )
            project = Project(
                id=uuid4(),
                workspace_id=ws.id,
                name=f"P5 Checkout {run_tag}",
                slug=f"p5-checkout-{run_tag}",
                environment="development",
            )
            session.add_all([member, project])
            await session.flush()

            incident = Incident(
                id=uuid4(),
                workspace_id=ws.id,
                project_id=project.id,
                title="Checkout latency spike (P5 E2E)",
                symptom_summary="p99 latency spiked to 950ms after timeout config change",
                service_names=["checkout-api"],
                severity="high",
                correlation_id=corr_id,
                detected_at=now,
            )
            session.add(incident)
            await session.flush()

            ev_metric = CoreEvidenceRow(
                id=uuid4(),
                workspace_id=ws.id,
                incident_id=incident.id,
                external_evidence_id=f"tel-p5-{run_tag}",
                source_agent="telemetry",
                category="metric_anomaly",
                title="p99 latency spike",
                summary="p99 latency spiked to 950ms",
                provenance={"metric_name": "latency_p99_ms", "value": 950.0, "unit": "ms"},
                observed_at=now - timedelta(minutes=2),
            )
            ev_change = CoreEvidenceRow(
                id=uuid4(),
                workspace_id=ws.id,
                incident_id=incident.id,
                external_evidence_id=f"chg-p5-{run_tag}",
                source_agent="code_change",
                category="config_change",
                title="Timeout config lowered",
                summary="Lowered upstream timeout from 5s to 1s",
                provenance={"change_type": "config", "revision": "deadbeef"},
                observed_at=now - timedelta(minutes=3),
            )
            session.add_all([ev_metric, ev_change])
            await session.flush()

            # 2. Enqueue durable investigation + outbox event via real InvestigationService.
            inv, job = await service.start_investigation(
                session,
                workspace_id=ws.id,
                incident_id=incident.id,
                actor_id=user.id,
                correlation_id=corr_id,
                enable_verification_llm=True,
                max_refinement_retries=0,
            )
            await session.commit()
            inv_id = inv.id
            job_id = job.id
            inc_id = incident.id
            ws_id = ws.id

        # 3. Ensure Redis Streams consumer group exists and dispatch outbox -> Redis Streams.
        await transport.ensure_group(stream_name=stream_name, group_name=group_name)
        dispatcher = OutboxDispatcher(
            session_factory=session_factory,
            transport=transport,
            environment=ENV_NAME,
            batch_size=20,
        )
        dispatch_result = await dispatcher.dispatch_once()
        if dispatch_result.published < 1:
            raise RuntimeError(f"Expected outbox publish, got {dispatch_result}")

        # 4. Run real AsyncWorker + create_ai_investigation_handler -> HttpAIGateway -> AI HTTP.
        registry = JobHandlerRegistry()
        registry.register(
            JobType.AI_INVESTIGATION_PENDING,
            create_ai_investigation_handler(gateway=gateway, service=service),
        )
        worker = AsyncWorker(
            session_factory=session_factory,
            transport=transport,
            registry=registry,
            stream_name=stream_name,
            group_name=group_name,
        )
        processed = 0
        for _ in range(10):
            count = await worker.poll_once()
            processed += count
            async with session_factory() as check_s:
                cur_inv = await check_s.get(Investigation, inv_id)
                if cur_inv is not None and cur_inv.completed_at is not None:
                    break
            if count == 0:
                await asyncio.sleep(0.2)

        # 5. Verify PostgreSQL persistence across ALL related tables.
        async with session_factory() as session:
            persisted_inv = await session.get(Investigation, inv_id)
            persisted_job = await session.get(JobRecord, job_id)
            if persisted_inv is None or persisted_job is None:
                raise RuntimeError("Persisted investigation or job record missing")
            if persisted_inv.completed_at is None:
                raise RuntimeError(
                    f"Investigation did not complete; status={persisted_inv.status}, "
                    f"failure={persisted_inv.failure_category}, job_status={persisted_job.status}"
                )
            if persisted_inv.approval_required is not True:
                raise RuntimeError("Safety invariant violated: approval_required must be True")
            if persisted_inv.remediation_executed is not False:
                raise RuntimeError("Safety invariant violated: remediation_executed must be False")

            diag_count = int(
                (
                    await session.execute(
                        select(func.count(Diagnosis.id)).where(
                            Diagnosis.investigation_id == inv_id
                        )
                    )
                ).scalar_one()
            )
            ver_count = int(
                (
                    await session.execute(
                        select(func.count(VerificationResult.id)).where(
                            VerificationResult.investigation_id == inv_id
                        )
                    )
                ).scalar_one()
            )
            agent_count = int(
                (
                    await session.execute(
                        select(func.count(AgentExecutionRun.id)).where(
                            AgentExecutionRun.investigation_id == inv_id
                        )
                    )
                ).scalar_one()
            )
            audit_count = int(
                (
                    await session.execute(
                        select(func.count(AuditEvent.id)).where(AuditEvent.workspace_id == ws_id)
                    )
                ).scalar_one()
            )

            evidence_out = {
                "result": "PHASE5_FULL_E2E_OK",
                "incident_id": str(inc_id),
                "investigation_id": str(inv_id),
                "job_id": str(job_id),
                "correlation_id": corr_id,
                "job_status": persisted_job.status,
                "investigation_status": persisted_inv.status,
                "verification_verdict": persisted_inv.verification_verdict,
                "confidence_score": (
                    float(persisted_inv.confidence_score)
                    if persisted_inv.confidence_score is not None
                    else None
                ),
                "confidence_level": persisted_inv.confidence_level,
                "total_duration_ms": persisted_inv.total_duration_ms,
                "token_usage": persisted_inv.token_usage,
                "approval_required": persisted_inv.approval_required,
                "remediation_executed": persisted_inv.remediation_executed,
                "outbox_published": dispatch_result.published,
                "worker_processed": processed,
                "diagnoses_persisted": diag_count,
                "verifications_persisted": ver_count,
                "agent_runs_persisted": agent_count,
                "audit_events_persisted": audit_count,
            }
            print(json.dumps(evidence_out, indent=2))
    finally:
        await gateway.aclose()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
