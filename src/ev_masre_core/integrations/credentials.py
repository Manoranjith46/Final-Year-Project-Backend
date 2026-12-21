"""AES-256-GCM authenticated encryption for integration provider credentials.

Uses Associated Authenticated Data (AAD) bound to ``workspace_id``,
``integration_id``, and ``key_version`` so ciphertext cannot be substituted
across tenants or integrations.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ev_masre_core.shared.errors import AppError, ValidationAppError


def _build_aad(*, workspace_id: UUID, integration_id: UUID, key_version: str) -> bytes:
    return f"ev-masre:{workspace_id}:{integration_id}:{key_version}".encode()


def _decode_key(raw_b64: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(raw_b64.strip().encode("ascii"))
    except Exception as exc:
        raise ValidationAppError(
            "Invalid credential encryption key encoding.",
            code="encryption_config_error",
            status_code=500,
        ) from exc
    if len(key) != 32:
        raise ValidationAppError(
            "Credential encryption key must decode to exactly 32 bytes (AES-256).",
            code="encryption_config_error",
            status_code=500,
        )
    return key


@dataclass(frozen=True, slots=True)
class EncryptedCredentialBlob:
    """Ciphertext bundle safe for PostgreSQL persistence."""

    key_version: str
    ciphertext: bytes
    nonce: bytes
    aad_hash: str


class CredentialCipher:
    """AEAD (AES-256-GCM) cipher supporting versioned keys for rotation."""

    def __init__(self, *, active_key_version: str, keys_b64: dict[str, str]) -> None:
        """Initialize cipher with version-keyed 32-byte base64 keys."""
        if active_key_version not in keys_b64:
            raise ValidationAppError(
                f"Active credential key version '{active_key_version}' is not configured.",
                code="encryption_config_error",
                status_code=500,
            )
        self._active_version = active_key_version
        self._keys: dict[str, bytes] = {ver: _decode_key(val) for ver, val in keys_b64.items()}

    @property
    def active_key_version(self) -> str:
        """Return the active encryption key version."""
        return self._active_version

    def encrypt(
        self,
        *,
        workspace_id: UUID,
        integration_id: UUID,
        credential_payload: dict[str, Any],
    ) -> EncryptedCredentialBlob:
        """Encrypt a provider credential dictionary with AES-256-GCM."""
        key = self._keys[self._active_version]
        nonce = os.urandom(12)
        aad = _build_aad(
            workspace_id=workspace_id,
            integration_id=integration_id,
            key_version=self._active_version,
        )
        plaintext = json.dumps(credential_payload, separators=(",", ":")).encode("utf-8")
        ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
        aad_hash = hashlib.sha256(aad).hexdigest()
        return EncryptedCredentialBlob(
            key_version=self._active_version,
            ciphertext=ciphertext,
            nonce=nonce,
            aad_hash=aad_hash,
        )

    def decrypt(
        self,
        *,
        workspace_id: UUID,
        integration_id: UUID,
        key_version: str,
        ciphertext: bytes,
        nonce: bytes,
        aad_hash: str,
    ) -> dict[str, Any]:
        """Decrypt and authenticate a credential blob bound to its tenant & integration."""
        key = self._keys.get(key_version)
        if key is None:
            raise AppError(
                "Required credential decryption key version is unavailable.",
                code="decryption_key_missing",
                status_code=500,
            )
        aad = _build_aad(
            workspace_id=workspace_id,
            integration_id=integration_id,
            key_version=key_version,
        )
        if hashlib.sha256(aad).hexdigest() != aad_hash:
            raise AppError(
                "Credential integrity check failed (AAD mismatch).",
                code="credential_integrity_failed",
                status_code=500,
            )
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
            parsed: Any = json.loads(plaintext.decode("utf-8"))
        except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
            raise AppError(
                "Unable to decrypt integration credential.",
                code="credential_decryption_failed",
                status_code=500,
            ) from exc
        if not isinstance(parsed, dict):
            raise AppError(
                "Decrypted credential payload has invalid structure.",
                code="credential_decryption_failed",
                status_code=500,
            )
        return parsed
