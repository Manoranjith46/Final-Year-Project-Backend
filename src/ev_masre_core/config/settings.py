"""Environment-based typed configuration for EV-MASRE Core Backend."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from ev_masre_core.helpers.env_config import (
    get_env_defaults,
    get_process_environ,
    load_static_dotenv,
    normalize_environment_name,
    read_dotenv_file,
)

DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://ev_masre:test-only@localhost:5432/ev_masre_test"
DEFAULT_TEST_REDIS_URL = "redis://localhost:6379/15"


class ConfigurationError(ValueError):
    """Raised when backend environment configuration is missing or invalid."""


class Environment(StrEnum):
    """Supported runtime environments."""

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"

    @classmethod
    def parse(cls, raw: str) -> Environment:
        """Parse an environment string strictly without silent fallback.

        Args:
            raw: Raw environment name.

        Returns:
            Parsed :class:`Environment`.

        Raises:
            ConfigurationError: If ``raw`` is blank or unrecognized.
        """
        try:
            canonical = normalize_environment_name(raw)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc
        return cls(canonical)


class LogFormat(StrEnum):
    """Supported log output formats."""

    TEXT = "text"
    JSON = "json"


def _parse_csv_list(value: Any) -> list[str]:
    """Parse comma-separated strings or sequences into a stripped list."""
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError("Expected a comma-separated string or list of strings.")


def _validate_url_scheme(raw_url: str, allowed_schemes: tuple[str, ...], label: str) -> str:
    """Validate URL syntax and scheme without logging secret credentials."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError(f"{label} must not be empty.")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in allowed_schemes:
        schemes = ", ".join(allowed_schemes)
        raise ValueError(f"{label} must use one of schemes: {schemes}.")
    if not parsed.hostname:
        raise ValueError(f"{label} must include a valid hostname.")
    return cleaned


class Settings(BaseSettings):
    """Typed, validated configuration for the EV-MASRE Core Backend.

    Secrets (``database_url``, ``redis_url``) are wrapped in :class:`SecretStr`
    so ``repr()`` and serialization do not expose embedded credentials.
    """

    model_config = SettingsConfigDict(
        env_ignore_empty=False,
        extra="ignore",
        populate_by_name=True,
        str_strip_whitespace=True,
    )

    environment: Environment = Environment.DEVELOPMENT
    app_name: str = Field(default="EV-MASRE Core Backend", min_length=1, max_length=120)
    app_version: str = Field(default="0.1.0", min_length=1, max_length=40)
    debug: bool = False

    api_v1_prefix: str = Field(default="/api/v1", min_length=2, max_length=50)
    host: str = Field(default="127.0.0.1", min_length=1, max_length=255)
    port: int = Field(default=8000, ge=1, le=65535)
    allowed_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )
    trust_proxy_headers: bool = False
    trusted_proxy_ips: Annotated[list[str], NoDecode] = Field(default_factory=list)

    log_level: str = Field(default="INFO")
    log_format: LogFormat = LogFormat.JSON

    database_url: SecretStr = Field(default=SecretStr(DEFAULT_TEST_DATABASE_URL))
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    database_pool_timeout_seconds: float = Field(default=10.0, gt=0.0, le=120.0)
    database_connect_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    database_echo: bool = False

    redis_url: SecretStr = Field(default=SecretStr(DEFAULT_TEST_REDIS_URL))
    redis_connect_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    redis_socket_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)

    readiness_timeout_seconds: float = Field(default=3.0, gt=0.0, le=30.0)
    shutdown_timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)

    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    cors_allow_credentials: bool = True
    max_request_size_bytes: int = Field(default=1_048_576, ge=1024, le=52_428_800)

    # Private AI service integration (Phase 8 / Final Integration Phase 2).
    # Client timeout (60s) exceeds AI's default 45s investigation deadline to
    # avoid ambiguous client-side timeouts during response serialization/transit.
    ai_service_url: str | None = None
    ai_service_token: SecretStr = Field(default=SecretStr(""))
    ai_service_contract_version: str = Field(default="1.0", min_length=1, max_length=32)
    ai_service_timeout_seconds: float = Field(default=60.0, gt=0.0, le=600.0)
    ai_service_max_response_bytes: int = Field(default=5_242_880, ge=1024, le=52_428_800)

    # Authentication & Authorization (Phase 4)
    jwt_signing_key: SecretStr = Field(
        default=SecretStr("dev-only-insecure-change-me-min-32-chars!!")
    )
    jwt_algorithm: str = Field(default="HS256")
    jwt_allowed_algorithms: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["HS256"]
    )
    jwt_issuer: str = Field(default="ev-masre-core", min_length=1, max_length=128)
    jwt_audience: str = Field(default="ev-masre-api", min_length=1, max_length=128)
    access_token_expire_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    session_max_lifetime_days: int = Field(default=30, ge=1, le=180)
    password_min_length: int = Field(default=12, ge=8, le=128)
    password_max_length: int = Field(default=128, ge=32, le=512)
    password_reset_expire_minutes: int = Field(default=30, ge=5, le=120)
    refresh_cookie_name: str = Field(default="ev_masre_refresh", min_length=1, max_length=64)
    refresh_cookie_secure: bool = True
    refresh_cookie_samesite: str = Field(default="lax")
    refresh_cookie_path: str = Field(default="/api/v1/auth")
    csrf_enforce_origin: bool = True
    auth_rate_limit_enabled: bool = True
    auth_rate_limit_window_seconds: int = Field(default=60, ge=10, le=3600)
    auth_rate_limit_login_max: int = Field(default=10, ge=1, le=1000)
    auth_rate_limit_register_max: int = Field(default=5, ge=1, le=1000)
    auth_rate_limit_refresh_max: int = Field(default=30, ge=1, le=1000)
    auth_rate_limit_reset_max: int = Field(default=5, ge=1, le=1000)
    auth_rate_limit_fail_closed: bool = True
    auth_public_registration_enabled: bool = True

    # External Integrations & Connector Security (Phase 5)
    # 32-byte URL-safe base64 key (AES-256-GCM). Production MUST inject externally.
    credential_encryption_key: SecretStr = Field(
        default=SecretStr("ZGV2LW9ubHktaW5zZWN1cmUta2V5LTMyLWJ5dGVzISE=")
    )
    credential_key_version: str = Field(default="v1", min_length=1, max_length=64)
    connector_connect_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    connector_read_timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    connector_max_retries: int = Field(default=2, ge=0, le=5)
    connector_max_response_bytes: int = Field(default=5_242_880, ge=1024, le=52_428_800)
    connector_max_concurrency: int = Field(default=10, ge=1, le=100)
    connector_allow_http_dev: bool = False
    connector_allowed_private_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("environment", mode="before")
    @classmethod
    def _validate_environment(cls, value: Any) -> Environment:
        if isinstance(value, Environment):
            return value
        if isinstance(value, str):
            return Environment.parse(value)
        raise ValueError("ENVIRONMENT must be a valid environment name.")

    @field_validator("api_v1_prefix")
    @classmethod
    def _validate_api_prefix(cls, value: str) -> str:
        if not value.startswith("/") or value.endswith("/"):
            raise ValueError("API_V1_PREFIX must start with '/' and must not end with '/'.")
        return value

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of: {', '.join(sorted(allowed))}.")
        return normalized

    @field_validator(
        "allowed_hosts",
        "trusted_proxy_ips",
        "cors_allowed_origins",
        "jwt_allowed_algorithms",
        "connector_allowed_private_hosts",
        mode="before",
    )
    @classmethod
    def _validate_csv_lists(cls, value: Any) -> list[str]:
        return _parse_csv_list(value)

    @field_validator("refresh_cookie_samesite")
    @classmethod
    def _validate_samesite(cls, value: str) -> str:
        lowered = value.strip().lower()
        if lowered not in {"lax", "strict", "none"}:
            raise ValueError("REFRESH_COOKIE_SAMESITE must be 'lax', 'strict', or 'none'.")
        return lowered

    @field_validator("jwt_algorithm")
    @classmethod
    def _validate_jwt_algorithm(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned == "NONE" or cleaned not in {"HS256", "HS384", "HS512", "RS256", "ES256"}:
            raise ValueError(f"Unsupported JWT_ALGORITHM: '{value}'.")
        return cleaned

    @field_validator("database_url", mode="after")
    @classmethod
    def _validate_database_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        _validate_url_scheme(
            raw,
            ("postgresql+asyncpg", "postgresql"),
            "DATABASE_URL",
        )
        return SecretStr(raw.strip())

    @field_validator("redis_url", mode="after")
    @classmethod
    def _validate_redis_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        _validate_url_scheme(raw, ("redis", "rediss"), "REDIS_URL")
        return SecretStr(raw.strip())

    @field_validator("ai_service_url", mode="before")
    @classmethod
    def _normalize_ai_url(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        _validate_url_scheme(text, ("http", "https"), "AI_SERVICE_URL")
        parsed = urlsplit(text)
        if parsed.username or parsed.password:
            raise ValueError("AI_SERVICE_URL must not contain embedded credentials.")
        return text.rstrip("/")

    @model_validator(mode="after")
    def _validate_security_invariants(self) -> Settings:
        if self.cors_allow_credentials and "*" in self.cors_allowed_origins:
            raise ValueError(
                "CORS_ALLOWED_ORIGINS cannot contain '*' when CORS_ALLOW_CREDENTIALS is true."
            )

        for origin in self.cors_allowed_origins:
            if origin != "*":
                parsed = urlsplit(origin)
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    raise ValueError(f"Invalid CORS origin: '{origin}'.")

        if self.jwt_algorithm not in self.jwt_allowed_algorithms:
            raise ValueError("JWT_ALGORITHM must be included in JWT_ALLOWED_ALGORITHMS.")
        if "NONE" in {a.upper() for a in self.jwt_allowed_algorithms}:
            raise ValueError("JWT_ALLOWED_ALGORITHMS must never allow 'none'.")
        if self.password_min_length > self.password_max_length:
            raise ValueError("PASSWORD_MIN_LENGTH must not exceed PASSWORD_MAX_LENGTH.")
        if self.refresh_cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError("REFRESH_COOKIE_SECURE must be true when SameSite is 'none'.")

        if self.environment is Environment.PRODUCTION:
            if self.debug:
                raise ValueError("DEBUG must be false in production.")
            if "*" in self.cors_allowed_origins:
                raise ValueError("Wildcard CORS origins are forbidden in production.")
            if "*" in self.allowed_hosts or not self.allowed_hosts:
                raise ValueError(
                    "ALLOWED_HOSTS must list explicit hosts and forbid '*' in production."
                )
            if self.database_echo:
                raise ValueError("DATABASE_ECHO must be false in production.")
            if not self.refresh_cookie_secure:
                raise ValueError("REFRESH_COOKIE_SECURE must be true in production.")
            signing_val = self.jwt_signing_key.get_secret_value()
            if len(signing_val) < 32 or "dev-only-insecure" in signing_val:
                raise ValueError(
                    "JWT_SIGNING_KEY must be a strong secret (>=32 chars) in production."
                )
            if self.connector_allow_http_dev:
                raise ValueError("CONNECTOR_ALLOW_HTTP_DEV must be false in production.")
            enc_val = self.credential_encryption_key.get_secret_value()
            if "ZGV2LW9ubHktaW5zZWN1cmU" in enc_val:
                raise ValueError("CREDENTIAL_ENCRYPTION_KEY must be injected in production.")

        if self.environment is Environment.TEST:
            db_name = urlsplit(self.database_url.get_secret_value()).path.lstrip("/").lower()
            if "prod" in db_name:
                raise ValueError("TEST environment must not target a production database URL.")

        return self

    @property
    def docs_enabled(self) -> bool:
        """Return whether interactive OpenAPI docs should be exposed."""
        return get_env_defaults(self.environment.value).docs_enabled

    def safe_summary(self) -> dict[str, Any]:
        """Return a non-sensitive configuration summary safe for logs/diagnostics."""
        db_parsed = urlsplit(self.database_url.get_secret_value())
        redis_parsed = urlsplit(self.redis_url.get_secret_value())
        return {
            "app_name": self.app_name,
            "app_version": self.app_version,
            "environment": self.environment.value,
            "debug": self.debug,
            "api_v1_prefix": self.api_v1_prefix,
            "host": self.host,
            "port": self.port,
            "log_level": self.log_level,
            "log_format": self.log_format.value,
            "docs_enabled": self.docs_enabled,
            "database_scheme": db_parsed.scheme,
            "database_host": db_parsed.hostname,
            "database_port": db_parsed.port,
            "database_name": db_parsed.path.lstrip("/") or None,
            "redis_scheme": redis_parsed.scheme,
            "redis_host": redis_parsed.hostname,
            "redis_port": redis_parsed.port,
            "cors_allowed_origins_count": len(self.cors_allowed_origins),
            "max_request_size_bytes": self.max_request_size_bytes,
            "ai_service_configured": self.ai_service_url is not None,
        }


def _apply_env_defaults(environment: Environment, merged: dict[str, Any]) -> None:
    """Populate dynamic environment defaults from ``helpers.env_config``."""
    defaults = get_env_defaults(environment.value)
    merged.setdefault("debug", defaults.debug)
    merged.setdefault("log_level", defaults.log_level)
    merged.setdefault("log_format", defaults.log_format)
    merged.setdefault("refresh_cookie_secure", defaults.refresh_cookie_secure)


def _normalize_keys(mapping: Mapping[str, str]) -> dict[str, Any]:
    """Lowercase environment variable keys for Settings initialization."""
    return {k.lower(): v for k, v in mapping.items()}


def load_settings(
    *,
    env_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
    allow_dotenv: bool = True,
) -> Settings:
    """Load and validate :class:`Settings` via ``ev_masre_core.helpers.env_config``.

    Precedence (highest to lowest):
        1. Process environment variables (``environ`` or helper-read ``os.environ``)
        2. Single static ``.env`` file
           (``dev`` / ``staging`` only; NEVER ``production`` or ``test``)
        3. Dynamic per-environment defaults from ``helpers/env_config.py``
    """
    proc_env = get_process_environ(environ)
    base_dir = Path.cwd() if env_dir is None else env_dir

    raw_env = proc_env.get("ENVIRONMENT")

    if raw_env is not None:
        environment = Environment.parse(raw_env)
    else:
        fallback_dotenv = read_dotenv_file(base_dir / ".env") if allow_dotenv else {}
        dotenv_env = fallback_dotenv.get("ENVIRONMENT")
        if dotenv_env is not None:
            parsed = Environment.parse(dotenv_env)
            if parsed is Environment.PRODUCTION:
                raise ConfigurationError(
                    "ENVIRONMENT=production must be set in the process environment, "
                    "not solely in a local .env file."
                )
            environment = parsed
        else:
            environment = Environment.DEVELOPMENT

    merged: dict[str, Any] = {}
    if allow_dotenv and environment in {Environment.DEVELOPMENT, Environment.STAGING}:
        merged.update(_normalize_keys(load_static_dotenv(base_dir, environment=environment.value)))

    merged.update(_normalize_keys(proc_env))
    merged["environment"] = environment
    _apply_env_defaults(environment, merged)

    if environment is Environment.PRODUCTION:
        if "database_url" not in merged or not str(merged["database_url"]).strip():
            raise ConfigurationError("DATABASE_URL is required in production.")
        if "redis_url" not in merged or not str(merged["redis_url"]).strip():
            raise ConfigurationError("REDIS_URL is required in production.")
        if "allowed_hosts" not in merged or not str(merged["allowed_hosts"]).strip():
            raise ConfigurationError("ALLOWED_HOSTS is required in production.")
        if "jwt_signing_key" not in merged or not str(merged["jwt_signing_key"]).strip():
            raise ConfigurationError("JWT_SIGNING_KEY is required in production.")

    try:
        return Settings(**merged)
    except Exception as exc:
        raise ConfigurationError(f"Invalid configuration: {exc}") from exc
