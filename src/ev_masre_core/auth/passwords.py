"""Argon2id password hashing, verification, policy checks, and rehashing support."""

from __future__ import annotations

import asyncio

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from ev_masre_core.shared.errors import ValidationAppError

_hasher = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)
# Precomputed dummy Argon2id hash for timing-equalized verification of unknown users.
_DUMMY_HASH = _hasher.hash("ev-masre-dummy-non-loginable-timing-equalizer")


def validate_password_policy(
    password: str,
    *,
    min_length: int = 12,
    max_length: int = 128,
) -> None:
    """Validate password length and basic complexity without truncating input.

    Raises:
        ValidationAppError: If the password violates length or complexity rules.
    """
    if len(password) < min_length:
        raise ValidationAppError(
            f"Password must be at least {min_length} characters long.",
            code="weak_password",
        )
    if len(password) > max_length:
        raise ValidationAppError(
            f"Password must not exceed {max_length} characters.",
            code="password_too_long",
        )
    has_upper = any(ch.isupper() for ch in password)
    has_lower = any(ch.islower() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    if not (has_upper and has_lower and has_digit):
        raise ValidationAppError(
            "Password must include uppercase, lowercase, and numeric characters.",
            code="weak_password",
        )


def _hash_sync(password: str) -> str:
    return _hasher.hash(password)


def _verify_sync(password_hash: str, password: str) -> bool:
    try:
        return bool(_hasher.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def hash_password(password: str) -> str:
    """Hash a password with Argon2id off the async event loop."""
    return await asyncio.to_thread(_hash_sync, password)


async def verify_password(password_hash: str, password: str) -> bool:
    """Verify a password against an Argon2id hash off the async event loop."""
    return await asyncio.to_thread(_verify_sync, password_hash, password)


async def verify_dummy_password(password: str) -> None:
    """Execute a dummy Argon2id check to reduce user-existence timing signals."""
    await asyncio.to_thread(_verify_sync, _DUMMY_HASH, password)


def needs_rehash(password_hash: str) -> bool:
    """Return ``True`` when an existing hash should be upgraded to current params."""
    try:
        return bool(_hasher.check_needs_rehash(password_hash))
    except InvalidHashError:
        return False
