"""Sandboxed local artifact store with path-traversal protection and SHA-256 verification."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

MAX_ARTIFACT_BYTES = 10_485_760  # 10 MiB hard cap per generated report artifact.
_SAFE_EXT = frozenset({"pdf", "json", "md"})
_SAFE_FILENAME = re.compile(r"[^a-zA-Z0-9._-]+")


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    """Metadata describing a verified, atomically published report artifact."""

    storage_key: str
    size_bytes: int
    sha256: str


def sanitize_download_filename(raw_name: str, *, extension: str) -> str:
    """Build a safe ``Content-Disposition`` filename without path separators."""
    ext = extension.strip().lower().lstrip(".")
    if ext not in _SAFE_EXT:
        ext = "bin"
    base = _SAFE_FILENAME.sub("_", raw_name.strip()).strip("._") or "incident-report"
    return f"{base[:80]}.{ext}"


class LocalArtifactStore:
    """Minimal filesystem artifact store rooted strictly inside ``root_dir``.

    Enforces:
    - Strict ``Path.resolve().is_relative_to(root)`` containment (blocks traversal).
    - Atomic write to temporary file followed by ``os.replace``.
    - SHA-256 integrity hash computed before publication and checked on read.
    - Bounded artifact size cap.
    """

    def __init__(self, root_dir: Path, *, max_bytes: int = MAX_ARTIFACT_BYTES) -> None:
        """Initialize store with resolved root directory."""
        self._root = root_dir.resolve()
        self._max_bytes = max(1024, max_bytes)

    def _resolve_safe(self, storage_key: str) -> Path:
        if not storage_key or "\x00" in storage_key or ".." in Path(storage_key).parts:
            raise ValueError("Invalid artifact storage key.")
        candidate = (self._root / storage_key).resolve()
        if not candidate.is_relative_to(self._root):
            raise ValueError("Artifact storage key escapes configured root directory.")
        return candidate

    def write_bytes(
        self,
        *,
        workspace_id: UUID,
        report_id: UUID,
        extension: str,
        data: bytes,
    ) -> StoredArtifact:
        """Atomically persist report bytes and return verified metadata."""
        ext = extension.strip().lower().lstrip(".")
        if ext not in _SAFE_EXT:
            raise ValueError(f"Unsupported report artifact extension: '{ext}'.")
        if len(data) > self._max_bytes:
            raise ValueError(f"Artifact exceeds maximum allowed size ({self._max_bytes} bytes).")

        storage_key = f"{workspace_id}/{report_id}.{ext}"
        target = self._resolve_safe(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(f".{ext}.tmp")
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target)
        digest = hashlib.sha256(data).hexdigest()
        return StoredArtifact(storage_key=storage_key, size_bytes=len(data), sha256=digest)

    def read_verified(self, *, storage_key: str, expected_sha256: str | None = None) -> bytes:
        """Read artifact bytes strictly inside root and verify SHA-256 when provided."""
        target = self._resolve_safe(storage_key)
        if not target.is_file():
            raise FileNotFoundError("Report artifact is missing.")
        data = target.read_bytes()
        if expected_sha256 is not None:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise ValueError("Report artifact integrity verification failed.")
        return data

    def delete(self, *, storage_key: str) -> bool:
        """Delete an artifact inside root if present (returns ``True`` if removed)."""
        target = self._resolve_safe(storage_key)
        if not target.is_file():
            return False
        target.unlink()
        return True


__all__ = [
    "MAX_ARTIFACT_BYTES",
    "LocalArtifactStore",
    "StoredArtifact",
    "sanitize_download_filename",
]
