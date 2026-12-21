"""Unit tests for environment-based typed configuration."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from ev_masre_core.config import ConfigurationError, Environment, LogFormat, Settings, load_settings


def test_environment_aliases_and_strict_parse() -> None:
    assert Environment.parse("dev") is Environment.DEVELOPMENT
    assert Environment.parse("DEVELOPMENT") is Environment.DEVELOPMENT
    assert Environment.parse("staging") is Environment.STAGING
    assert Environment.parse("stage") is Environment.STAGING
    assert Environment.parse("prod") is Environment.PRODUCTION
    assert Environment.parse("production") is Environment.PRODUCTION
    assert Environment.parse("test") is Environment.TEST

    with pytest.raises(ConfigurationError, match="Invalid ENVIRONMENT"):
        Environment.parse("sandbox")
    with pytest.raises(ConfigurationError, match="Invalid ENVIRONMENT"):
        Environment.parse("")


def test_load_settings_defaults_and_precedence(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "ENVIRONMENT=dev\nLOG_LEVEL=INFO\nPORT=9001\n",
        encoding="utf-8",
    )
    settings = load_settings(env_dir=tmp_path, environ={"PORT": "9002"})
    assert settings.environment is Environment.DEVELOPMENT
    assert settings.log_level == "INFO"
    assert settings.port == 9002
    assert settings.log_format is LogFormat.TEXT
    assert settings.docs_enabled is True


def test_single_dotenv_with_environment_override(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("PORT=7000\nLOG_LEVEL=WARNING\n", encoding="utf-8")
    settings = load_settings(env_dir=tmp_path, environ={"ENVIRONMENT": "staging"})
    assert settings.environment is Environment.STAGING
    assert settings.port == 7000
    assert settings.log_level == "WARNING"
    assert settings.log_format is LogFormat.JSON


def test_production_rejects_dotenv_only_declaration(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("ENVIRONMENT=production\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="process environment"):
        load_settings(env_dir=tmp_path, environ={})


def test_production_ignores_dotenv_and_enforces_required_fields(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "DATABASE_URL=postgresql+asyncpg://u:p@db.internal:5432/ev\n"
        "REDIS_URL=redis://redis.internal:6379/0\n"
        "ALLOWED_HOSTS=api.example.com\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="DATABASE_URL is required"):
        load_settings(env_dir=tmp_path, environ={"ENVIRONMENT": "production"})

    with pytest.raises(ConfigurationError, match="REDIS_URL is required"):
        load_settings(
            env_dir=tmp_path,
            environ={
                "ENVIRONMENT": "production",
                "DATABASE_URL": "postgresql+asyncpg://u:p@db.internal:5432/ev",
            },
        )

    with pytest.raises(ConfigurationError, match="ALLOWED_HOSTS is required"):
        load_settings(
            env_dir=tmp_path,
            environ={
                "ENVIRONMENT": "production",
                "DATABASE_URL": "postgresql+asyncpg://u:p@db.internal:5432/ev",
                "REDIS_URL": "redis://redis.internal:6379/0",
            },
        )

    valid_prod = load_settings(
        env_dir=tmp_path,
        environ={
            "ENVIRONMENT": "production",
            "DATABASE_URL": "postgresql+asyncpg://u:supersecret@db.internal:5432/ev",
            "REDIS_URL": "rediss://:redissecret@redis.internal:6379/0",
            "ALLOWED_HOSTS": "api.example.com",
            "CORS_ALLOWED_ORIGINS": "https://app.example.com",
            "JWT_SIGNING_KEY": "prod-test-strong-signing-key-at-least-32-chars!!",
            "CREDENTIAL_ENCRYPTION_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        },
    )
    assert valid_prod.docs_enabled is False
    assert valid_prod.debug is False
    assert valid_prod.log_format is LogFormat.JSON


def test_production_security_invariants() -> None:
    with pytest.raises(ValueError, match="DEBUG must be false"):
        Settings(
            environment=Environment.PRODUCTION,
            debug=True,
            allowed_hosts=["api.example.com"],
        )
    with pytest.raises(ValueError, match="Wildcard CORS"):
        Settings(
            environment=Environment.PRODUCTION,
            cors_allow_credentials=False,
            cors_allowed_origins=["*"],
            allowed_hosts=["api.example.com"],
        )
    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        Settings(
            environment=Environment.PRODUCTION,
            allowed_hosts=["*"],
        )
    with pytest.raises(ValueError, match="DATABASE_ECHO"):
        Settings(
            environment=Environment.PRODUCTION,
            allowed_hosts=["api.example.com"],
            database_echo=True,
        )


def test_cors_and_url_and_test_db_validation() -> None:
    with pytest.raises(ValueError, match="cannot contain '\\*'"):
        Settings(cors_allow_credentials=True, cors_allowed_origins=["*"])

    with pytest.raises(ValueError, match="Invalid CORS origin"):
        Settings(cors_allowed_origins=["not-a-url"])

    with pytest.raises(ValueError, match="API_V1_PREFIX"):
        Settings(api_v1_prefix="api/v1/")

    with pytest.raises(ValueError, match="LOG_LEVEL"):
        Settings(log_level="VERBOSE")

    with pytest.raises(ValueError, match="DATABASE_URL must use one of schemes"):
        Settings(database_url=SecretStr("mysql://u:p@localhost/db"))

    with pytest.raises(ValueError, match="REDIS_URL must use one of schemes"):
        Settings(redis_url=SecretStr("http://localhost:6379"))

    with pytest.raises(ValueError, match="embedded credentials"):
        Settings(ai_service_url="http://user:pass@ai-service:8100")

    with pytest.raises(ValueError, match="production database URL"):
        Settings(
            environment=Environment.TEST,
            database_url=SecretStr("postgresql+asyncpg://u:p@localhost:5432/ev_masre_prod"),
        )


def test_ai_url_normalization_and_secret_redaction() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://ev_user:TopSecretPass!@db.local:5432/ev"),
        redis_url=SecretStr("redis://:RedisSecretPass!@redis.local:6379/0"),
        ai_service_url="  http://ai-service:8100/  ",
        cors_allowed_origins="http://localhost:3000, https://example.com",  # type: ignore[arg-type]
    )
    assert settings.ai_service_url == "http://ai-service:8100"
    assert settings.cors_allowed_origins == ["http://localhost:3000", "https://example.com"]
    assert "TopSecretPass!" not in repr(settings)
    assert "RedisSecretPass!" not in repr(settings)

    summary = settings.safe_summary()
    rendered = str(summary)
    assert "TopSecretPass!" not in rendered
    assert "RedisSecretPass!" not in rendered
    assert summary["database_host"] == "db.local"
    assert summary["redis_host"] == "redis.local"
    assert summary["ai_service_configured"] is True

    blank_ai = Settings(ai_service_url="   ")
    assert blank_ai.ai_service_url is None
