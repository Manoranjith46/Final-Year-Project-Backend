"""Authenticated, workspace-scoped WebSocket updates endpoint."""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from ev_masre_core.auth.tokens import verify_access_token
from ev_masre_core.persistence.repositories.identity import WorkspaceMemberRepository
from ev_masre_core.shared.errors import UnauthorizedError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["realtime"])

MAX_WS_MESSAGE_BYTES = 16_384


def ws_channel_for_workspace(workspace_id: UUID) -> str:
    """Return the workspace-scoped Redis Pub/Sub channel name."""
    return f"ev:ws:workspace:{workspace_id}"


def _extract_bearer_token(websocket: WebSocket) -> str | None:
    auth_header = websocket.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return None


def _is_origin_allowed(origin: str | None, allowed_origins: list[str]) -> bool:
    if not origin:
        return True
    if not allowed_origins:
        return False
    return origin.rstrip("/") in {item.rstrip("/") for item in allowed_origins}


@router.websocket("/ws")
async def workspace_events_ws(websocket: WebSocket) -> None:
    """Stream non-sensitive workspace progress events over WebSocket.

    Security controls:
    - Enforces ``Origin`` allowlist when an ``Origin`` header is supplied.
    - Requires a valid Bearer JWT access token in the ``Authorization`` header
      (never accepts plaintext tokens in URL query strings).
    - Requires an explicit ``workspace_id`` header or query parameter and verifies
      active workspace membership against PostgreSQL before accepting frames.
    - Bounds outbound/inbound frame size so oversized messages cannot exhaust resources.
    """
    settings = websocket.app.state.settings
    origin = websocket.headers.get("origin")
    if settings.csrf_enforce_origin and not _is_origin_allowed(
        origin, settings.cors_allowed_origins
    ):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="origin_not_allowed")
        return

    token = _extract_bearer_token(websocket)
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="missing_credentials")
        return

    try:
        claims = verify_access_token(settings, token)
    except UnauthorizedError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="invalid_token")
        return

    raw_ws_id = websocket.query_params.get("workspace_id") or websocket.headers.get(
        "x-workspace-id"
    )
    if not raw_ws_id:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="workspace_required")
        return
    try:
        workspace_id = UUID(raw_ws_id)
    except ValueError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="invalid_identifier")
        return

    postgres = websocket.app.state.postgres
    redis_mgr = websocket.app.state.redis
    async with postgres.session_factory() as session:
        member_repo = WorkspaceMemberRepository(session)
        membership = await member_repo.get_active_membership(
            workspace_id=workspace_id,
            user_id=claims.user_id,
        )
        if membership is None:
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION, reason="workspace_access_denied"
            )
            return

    await websocket.accept()
    channel = ws_channel_for_workspace(workspace_id)
    pubsub: Any = None
    try:
        if redis_mgr.is_initialized:
            client = redis_mgr.client
            if hasattr(client, "pubsub"):
                pubsub = client.pubsub()
                await pubsub.subscribe(channel)
        await websocket.send_text(
            json.dumps(
                {
                    "type": "connected",
                    "workspace_id": str(workspace_id),
                    "channel": channel,
                }
            )
        )
        while True:
            incoming = await websocket.receive_text()
            if len(incoming.encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
                await websocket.close(
                    code=status.WS_1009_MESSAGE_TOO_BIG, reason="message_too_large"
                )
                return
            if incoming.strip().lower() == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        logger.debug("WebSocket disconnected for workspace=%s", workspace_id)
    finally:
        if pubsub is not None:
            try:
                await pubsub.unsubscribe(channel)
                await pubsub.close()
            except Exception:  # pragma: no cover - best-effort cleanup
                logger.debug("WebSocket pubsub cleanup error for workspace=%s", workspace_id)


__all__ = ["MAX_WS_MESSAGE_BYTES", "router", "ws_channel_for_workspace"]
