"""Centralized environment variable access and dynamic per-environment defaults.

Design (matching ``ev_masre_ai.helpers.env_config``):
- Static variables (API keys, signing secrets, encryption keys, service URLs)
  live in ``.env`` (for local ``dev``/``staging``) or process env (``prod``/CI).
- Dynamic per-environment variables (``log_level``, ``log_format``, ``debug``,
  cookie security, etc.) are defined here in :data:`ENV_DEFAULTS` keyed by
  ``dev``, ``staging``, ``prod``, and ``test``.
- All environment variable reads inside ``src/ev_masre_core/`` route through
  this helper module only.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

_ENV_ALIASES: dict[str, str] = {
    "dev": "development",
    "development": "development",
    "staging": "staging",
    "stage": "staging",
    "prod": "production",
    "production": "production",
    "test": "test",
    "testing": "test",
}

_CANONICAL_TO_SHORT: dict[str, str] = {
    "development": "dev",
    "staging": "staging",
    "production": "prod",
    "test": "test",
}


@dataclass(frozen=True, slots=True)
class EnvDefaults:
    """Dynamic configuration defaults resolved from ``ENVIRONMENT``.

    Extend this dataclass and :data:`ENV_DEFAULTS` whenever new
    environment-dependent defaults (timeouts, feature flags, log settings)
    are added so ``.env`` only needs static secrets and explicit overrides.
    """

    debug: bool
    log_level: str
    log_format: str
    refresh_cookie_secure: bool
    docs_enabled: bool


# Single source of truth for dynamic per-environment values.
ENV_DEFAULTS: dict[str, EnvDefaults] = {
    "dev": EnvDefaults(
        debug=True,
        log_level="DEBUG",
        log_format="text",
        refresh_cookie_secure=True,
        docs_enabled=True,
    ),
    "staging": EnvDefaults(
        debug=False,
        log_level="INFO",
        log_format="json",
        refresh_cookie_secure=True,
        docs_enabled=True,
    ),
    "prod": EnvDefaults(
        debug=False,
        log_level="WARNING",
        log_format="json",
        refresh_cookie_secure=True,
        docs_enabled=False,
    ),
    "test": EnvDefaults(
        debug=False,
        log_level="WARNING",
        log_format="json",
        refresh_cookie_secure=True,
        docs_enabled=True,
    ),
}


def normalize_environment_name(raw_value: str) -> str:
    """Normalize ``ENVIRONMENT`` input to canonical environment name.

    Accepts short names (``dev``, ``staging``, ``stage``, ``prod``, ``test``,
    ``testing``) as well as canonical names (``development``, ``staging``,
    ``production``, ``test``).

    Raises:
        ValueError: If ``raw_value`` is blank or unsupported.
    """
    cleaned = raw_value.strip().lower()
    canonical = _ENV_ALIASES.get(cleaned)
    if canonical is None:
        supported = ", ".join(sorted(set(_ENV_ALIASES.values())))
        raise ValueError(f"Invalid ENVIRONMENT value '{raw_value}'. Expected one of: {supported}.")
    return canonical


def get_env_defaults(environment: str) -> EnvDefaults:
    """Return frozen :class:`EnvDefaults` for ``dev``, ``staging``, ``prod``, or ``test``."""
    canonical = normalize_environment_name(environment)
    short_key = _CANONICAL_TO_SHORT[canonical]
    return ENV_DEFAULTS[short_key]


def get_process_environ(override: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of the process environment (sole ``os.environ`` reader in Core)."""
    return dict(os.environ if override is None else override)


def read_dotenv_file(path: Path) -> dict[str, str]:
    """Parse a simple ``KEY=VALUE`` dotenv file without executing shell code."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def load_static_dotenv(base_dir: Path, *, environment: str) -> dict[str, str]:
    """Load static variables strictly from the single ``.env`` file.

    Never loads local ``.env`` files for ``production`` or ``test``.
    """
    canonical = normalize_environment_name(environment)
    if canonical not in {"development", "staging"}:
        return {}
    return read_dotenv_file(base_dir / ".env")


def get_env_value(
    key: str,
    *,
    default: str | None = None,
    env_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
    allow_dotenv: bool = True,
) -> str | None:
    """Resolve a single environment variable strictly via this helper module.

    Precedence:
        1. Process environment (``environ`` or ``os.environ``)
        2. Static ``.env`` (for ``development`` / ``staging`` only when allowed)
        3. Caller-provided ``default``
    """
    proc_env = get_process_environ(environ)
    if key in proc_env:
        return proc_env[key]
    if allow_dotenv:
        base_dir = Path.cwd() if env_dir is None else env_dir
        raw_env = proc_env.get("ENVIRONMENT")
        base_dotenv = read_dotenv_file(base_dir / ".env")
        if raw_env is None:
            raw_env = base_dotenv.get("ENVIRONMENT", "development")
        canonical = normalize_environment_name(raw_env)
        if canonical in {"development", "staging"}:
            static_values = load_static_dotenv(base_dir, environment=canonical)
            if key in static_values:
                return static_values[key]
    return default


__all__ = [
    "ENV_DEFAULTS",
    "EnvDefaults",
    "get_env_defaults",
    "get_env_value",
    "get_process_environ",
    "load_static_dotenv",
    "normalize_environment_name",
    "read_dotenv_file",
]
