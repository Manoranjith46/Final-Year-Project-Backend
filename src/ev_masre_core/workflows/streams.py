"""Redis 7-compatible Redis Streams transport adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from redis.exceptions import ResponseError

from ev_masre_core.workflows.contracts import (
    SUPPORTED_MESSAGE_VERSIONS,
    JobMessageEnvelope,
)


@runtime_checkable
class RedisStreamsClientProtocol(Protocol):
    """Minimal Redis 7 async protocol used for Streams operations."""

    async def xgroup_create(
        self, name: str, groupname: str, id: str = "$", mkstream: bool = False
    ) -> Any:
        """Create consumer group idempotently."""

    async def xadd(self, name: str, fields: dict[str, str]) -> Any:
        """Append message to stream."""

    async def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> Any:
        """Read messages via consumer group."""

    async def xack(self, name: str, groupname: str, *ids: str) -> Any:
        """Acknowledge processed stream message IDs."""

    async def xpending(self, name: str, groupname: str) -> Any:
        """Inspect pending-entry summary."""

    async def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> Any:
        """Reclaim stale pending messages from crashed consumers."""


@dataclass(frozen=True, slots=True)
class StreamEntry:
    """Validated message fetched from a Redis Stream."""

    stream_name: str
    message_id: str
    envelope: JobMessageEnvelope


def stream_name_for_env(*, environment: str, base_name: str) -> str:
    """Prefix stream names by environment so dev/test/staging never collide."""
    return f"ev:{environment.strip().lower()}:{base_name.strip().lower()}"


class RedisStreamsTransport:
    """Encapsulates Redis 7-compatible Streams operations with envelope validation."""

    def __init__(self, client: RedisStreamsClientProtocol) -> None:
        """Bind transport to an async Redis client."""
        self._client = client

    async def ensure_group(self, *, stream_name: str, group_name: str, start_id: str = "0") -> None:
        """Create consumer group starting at ``0`` so pre-existing work is never skipped."""
        try:
            await self._client.xgroup_create(stream_name, group_name, id=start_id, mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def publish(self, *, stream_name: str, envelope: JobMessageEnvelope) -> str:
        """Publish a validated, credential-free envelope JSON payload via ``XADD``."""
        raw = await self._client.xadd(
            stream_name,
            {
                "schema_version": envelope.schema_version,
                "envelope": envelope.model_dump_json(),
            },
        )
        return str(raw)

    def _parse_entry(self, stream_name: str, msg_id: str, fields: dict[str, Any]) -> StreamEntry:
        version = str(fields.get("schema_version", ""))
        if version not in SUPPORTED_MESSAGE_VERSIONS:
            raise ValueError(f"Unsupported stream message schema_version: '{version}'.")
        raw_json = fields.get("envelope")
        if not isinstance(raw_json, str) or not raw_json:
            raise ValueError("Missing envelope JSON payload in stream entry.")
        envelope = JobMessageEnvelope.model_validate_json(raw_json)
        return StreamEntry(stream_name=stream_name, message_id=str(msg_id), envelope=envelope)

    async def read_group(
        self,
        *,
        stream_name: str,
        group_name: str,
        consumer_name: str,
        count: int = 10,
        block_ms: int = 1000,
    ) -> tuple[list[StreamEntry], list[tuple[str, str]]]:
        """Read messages via ``XREADGROUP`` separating valid entries from malformed IDs."""
        response = await self._client.xreadgroup(
            groupname=group_name,
            consumername=consumer_name,
            streams={stream_name: ">"},
            count=max(1, min(count, 100)),
            block=block_ms,
        )
        entries: list[StreamEntry] = []
        malformed: list[tuple[str, str]] = []
        if not response:
            return entries, malformed
        for s_name, messages in response:
            for msg_id, fields in messages:
                try:
                    entries.append(self._parse_entry(str(s_name), str(msg_id), dict(fields)))
                except Exception as exc:
                    malformed.append((str(msg_id), type(exc).__name__))
        return entries, malformed

    async def ack(self, *, stream_name: str, group_name: str, message_id: str) -> int:
        """Acknowledge a durably disposed stream entry via ``XACK``."""
        return int(await self._client.xack(stream_name, group_name, message_id))

    async def pending_summary(self, *, stream_name: str, group_name: str) -> Any:
        """Inspect pending-entry count via ``XPENDING``."""
        return await self._client.xpending(stream_name, group_name)

    async def autoclaim_stale(
        self,
        *,
        stream_name: str,
        group_name: str,
        consumer_name: str,
        min_idle_ms: int = 120_000,
        count: int = 20,
    ) -> tuple[list[StreamEntry], list[tuple[str, str]]]:
        """Reclaim idle pending entries from dead workers via Redis 7 ``XAUTOCLAIM``."""
        result = await self._client.xautoclaim(
            name=stream_name,
            groupname=group_name,
            consumername=consumer_name,
            min_idle_time=min_idle_ms,
            start_id="0-0",
            count=count,
        )
        entries: list[StreamEntry] = []
        malformed: list[tuple[str, str]] = []
        messages = result[1] if isinstance(result, (list, tuple)) and len(result) >= 2 else []
        for msg_id, fields in messages:
            if not fields:
                continue
            try:
                entries.append(self._parse_entry(stream_name, str(msg_id), dict(fields)))
            except Exception as exc:
                malformed.append((str(msg_id), type(exc).__name__))
        return entries, malformed
