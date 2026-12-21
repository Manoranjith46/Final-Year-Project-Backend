"""Tests for centralized env helper and dynamic per-environment defaults."""

from __future__ import annotations

from pathlib import Path

import pytest

from ev_masre_core.helpers.env_config import (
    ENV_DEFAULTS,
    get_env_defaults,
    get_env_value,
    load_static_dotenv,
    normalize_environment_name,
)


def test_env_defaults_and_normalization() -> None:
    assert normalize_environment_name("dev") == "development"
    assert normalize_environment_name("STAGING") == "staging"
    assert normalize_environment_name("prod") == "production"
    assert normalize_environment_name("testing") == "test"

    with pytest.raises(ValueError, match="Invalid ENVIRONMENT"):
        normalize_environment_name("unknown")

    assert set(ENV_DEFAULTS.keys()) == {"dev", "staging", "prod", "test"}
    assert get_env_defaults("dev").log_level == "DEBUG"
    assert get_env_defaults("dev").log_format == "text"
    assert get_env_defaults("staging").log_level == "INFO"
    assert get_env_defaults("staging").log_format == "json"
    assert get_env_defaults("prod").log_level == "WARNING"
    assert get_env_defaults("prod").docs_enabled is False


def test_static_dotenv_loading_and_get_env_value(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "ENVIRONMENT=dev\nAPI_KEY=static-secret\nOVERRIDE_ME=from-base\n",
        encoding="utf-8",
    )

    loaded = load_static_dotenv(tmp_path, environment="dev")
    assert loaded["API_KEY"] == "static-secret"
    assert loaded["OVERRIDE_ME"] == "from-base"

    # Production and test NEVER load local dotenv files.
    assert load_static_dotenv(tmp_path, environment="prod") == {}
    assert load_static_dotenv(tmp_path, environment="test") == {}

    # Precedence: process env > .env > default.
    assert get_env_value("API_KEY", env_dir=tmp_path, environ={}) == "static-secret"
    assert get_env_value("OVERRIDE_ME", env_dir=tmp_path, environ={}) == "from-base"
    assert (
        get_env_value("API_KEY", env_dir=tmp_path, environ={"API_KEY": "from-proc"}) == "from-proc"
    )
    assert get_env_value("MISSING", env_dir=tmp_path, environ={}, default="fallback") == "fallback"
