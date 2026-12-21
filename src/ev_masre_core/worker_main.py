"""Standalone entrypoint for the EV-MASRE Core background worker process."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sys
from typing import cast

from ev_masre_core.ai_integration.gateway import HttpAIGateway
from ev_masre_core.ai_integration.service import InvestigationService
from ev_masre_core.ai_integration.worker_handler import create_ai_investigation_handler
from ev_masre_core.cache.redis import RedisManager
from ev_masre_core.config.settings import load_settings
from ev_masre_core.observability.logging import configure_logging, get_logger
from ev_masre_core.persistence.postgres import PostgresManager
from ev_masre_core.workflows.contracts import JobType
from ev_masre_core.workflows.handlers import JobHandlerRegistry, build_default_registry
from ev_masre_core.workflows.streams import (
    RedisStreamsClientProtocol,
    RedisStreamsTransport,
    stream_name_for_env,
)
from ev_masre_core.workflows.worker import AsyncWorker

logger = get_logger("worker_main")


async def _run_worker() -> None:
    settings = load_settings()
    configure_logging(settings)
    pg_manager = PostgresManager(settings)
    redis_manager = RedisManager(settings)
    pg_manager.initialize()
    redis_manager.initialize()
    gateway = HttpAIGateway.from_settings(settings)
    try:
        transport = RedisStreamsTransport(cast(RedisStreamsClientProtocol, redis_manager.client))
        if gateway is not None:
            registry = JobHandlerRegistry()
            registry.register(
                JobType.AI_INVESTIGATION_PENDING,
                create_ai_investigation_handler(
                    gateway=gateway,
                    service=InvestigationService(environment=settings.environment.value),
                ),
            )
        else:
            registry = build_default_registry()
        stream_name = stream_name_for_env(environment=settings.environment.value, base_name="jobs")
        group_name = f"ev-masre-workers-{settings.environment.value}"
        worker = AsyncWorker(
            session_factory=pg_manager.session_factory,
            transport=transport,
            registry=registry,
            stream_name=stream_name,
            group_name=group_name,
        )

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, worker.request_shutdown)

        logger.info(
            "Starting EV-MASRE worker.",
            extra={
                "event": "worker_startup",
                "consumer_id": worker.consumer_id,
                "stream_name": stream_name,
                "group_name": group_name,
            },
        )
        await worker.run_forever()
    finally:
        if gateway is not None:
            await gateway.aclose()
        await redis_manager.close()
        await pg_manager.dispose()


def main() -> None:
    """CLI entrypoint invoked by ``python -m ev_masre_core.worker_main``."""
    try:
        asyncio.run(_run_worker())
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(0)


if __name__ == "__main__":  # pragma: no cover
    main()
