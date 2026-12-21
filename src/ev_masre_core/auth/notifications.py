"""Notification port for password recovery (no live email provider configured)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class PasswordResetNotifier(Protocol):
    """Port for delivering password-reset tokens out-of-band."""

    async def send_reset_token(self, *, email: str, token: str, expires_minutes: int) -> None:
        """Deliver a reset token to ``email``."""


class DisabledPasswordResetNotifier:
    """Default no-op notifier when no live email provider is configured."""

    async def send_reset_token(self, *, email: str, token: str, expires_minutes: int) -> None:
        """Intentionally do nothing (never logs token or sends real email)."""
        _ = (email, token, expires_minutes)


@dataclass
class RecordingPasswordResetNotifier:
    """Test-only in-memory notifier capturing reset deliveries for verification."""

    sent: list[tuple[str, str, int]] = field(default_factory=list)

    async def send_reset_token(self, *, email: str, token: str, expires_minutes: int) -> None:
        """Record synthetic delivery in memory."""
        self.sent.append((email, token, expires_minutes))
