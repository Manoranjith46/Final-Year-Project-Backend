"""Unit & security tests for encryption, registry, permissions, SSRF, and HTTP client."""

from __future__ import annotations

import base64
import json
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ev_masre_core.config import Environment, Settings
from ev_masre_core.integrations.connectors import (
    PROMETHEUS_DESCRIPTOR,
    build_default_provider_registry,
    build_prometheus_connector,
)
from ev_masre_core.integrations.contracts import IntegrationContext, ProviderCapability
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.integrations.http_client import ConnectorError, ResilientConnectorHttpClient
from ev_masre_core.integrations.network import validate_connector_url
from ev_masre_core.integrations.permissions import (
    ReadPermission,
    check_read_permission,
    reject_action_execution,
    validate_repository_in_scope,
    validate_service_in_scope,
)
from ev_masre_core.shared.errors import AppError, ConflictError, ForbiddenError, ValidationAppError

_KEY_V1 = base64.urlsafe_b64encode(b"1" * 32).decode("ascii")
_KEY_V2 = base64.urlsafe_b64encode(b"2" * 32).decode("ascii")


def _settings(**overrides: object) -> Settings:
    data: dict[str, object] = {
        "environment": Environment.TEST,
        "credential_encryption_key": SecretStr(_KEY_V1),
        "connector_max_retries": 1,
        "connector_max_response_bytes": 1024,
    }
    data.update(overrides)
    return Settings(**data)  # type: ignore[arg-type]


def test_credential_cipher_round_trip_tamper_wrong_key_and_cross_tenant() -> None:
    cipher = CredentialCipher(active_key_version="v1", keys_b64={"v1": _KEY_V1, "v2": _KEY_V2})
    ws_a, ws_b, int_id = uuid4(), uuid4(), uuid4()
    blob = cipher.encrypt(
        workspace_id=ws_a,
        integration_id=int_id,
        credential_payload={"bearer_token": "super-secret-provider-tok"},
    )
    assert b"super-secret-provider-tok" not in blob.ciphertext
    decrypted = cipher.decrypt(
        workspace_id=ws_a,
        integration_id=int_id,
        key_version=blob.key_version,
        ciphertext=blob.ciphertext,
        nonce=blob.nonce,
        aad_hash=blob.aad_hash,
    )
    assert decrypted == {"bearer_token": "super-secret-provider-tok"}

    # Cross-tenant substitution rejected by AAD binding.
    with pytest.raises(AppError, match="AAD mismatch"):
        cipher.decrypt(
            workspace_id=ws_b,
            integration_id=int_id,
            key_version=blob.key_version,
            ciphertext=blob.ciphertext,
            nonce=blob.nonce,
            aad_hash=blob.aad_hash,
        )

    # Tampered ciphertext rejected.
    tampered = bytes([blob.ciphertext[0] ^ 0xFF]) + blob.ciphertext[1:]
    with pytest.raises(AppError, match="Unable to decrypt"):
        cipher.decrypt(
            workspace_id=ws_a,
            integration_id=int_id,
            key_version=blob.key_version,
            ciphertext=tampered,
            nonce=blob.nonce,
            aad_hash=blob.aad_hash,
        )

    # Wrong key fails decryption.
    wrong_cipher = CredentialCipher(active_key_version="v1", keys_b64={"v1": _KEY_V2})
    with pytest.raises(AppError, match="Unable to decrypt"):
        wrong_cipher.decrypt(
            workspace_id=ws_a,
            integration_id=int_id,
            key_version=blob.key_version,
            ciphertext=blob.ciphertext,
            nonce=blob.nonce,
            aad_hash=blob.aad_hash,
        )

    # Missing key version fails safely.
    with pytest.raises(AppError, match="unavailable"):
        wrong_cipher.decrypt(
            workspace_id=ws_a,
            integration_id=int_id,
            key_version="v99",
            ciphertext=blob.ciphertext,
            nonce=blob.nonce,
            aad_hash=blob.aad_hash,
        )

    # Invalid key config rejected.
    with pytest.raises(ValidationAppError):
        CredentialCipher(active_key_version="v1", keys_b64={"v2": _KEY_V2})
    with pytest.raises(ValidationAppError):
        CredentialCipher(active_key_version="v1", keys_b64={"v1": "c2hvcnQ="})


def test_registry_permissions_and_action_block() -> None:
    registry = build_default_provider_registry()
    names = [p.provider_type for p in registry.list_providers()]
    assert names == ["github", "loki", "prometheus"]

    with pytest.raises(ConflictError):
        registry.register(PROMETHEUS_DESCRIPTOR, build_prometheus_connector)
    with pytest.raises(ValidationAppError, match="Unsupported provider"):
        registry.get_descriptor("kubernetes")
    with pytest.raises(ValidationAppError, match="does not support"):
        registry.require_capability("prometheus", ProviderCapability.LOGS_QUERY)

    ctx = IntegrationContext(
        workspace_id=uuid4(),
        integration_id=uuid4(),
        provider_type="unknown",
        endpoint_url="https://example.com",
    )
    with pytest.raises(ValidationAppError, match="Unsupported provider"):
        registry.create(ctx, {}, _settings())

    check_read_permission({"read": ["metrics:read"]}, ReadPermission.METRICS_READ)
    with pytest.raises(ForbiddenError):
        check_read_permission({"read": []}, ReadPermission.LOGS_READ)
    with pytest.raises(ForbiddenError):
        reject_action_execution("deployment:rollback")

    validate_service_in_scope({"services": ["checkout-api"]}, "checkout-api")
    with pytest.raises(ForbiddenError):
        validate_service_in_scope({"services": ["checkout-api"]}, "billing-api")

    validate_repository_in_scope({"repositories": ["org/repo"]}, "org", "repo")
    with pytest.raises(ForbiddenError):
        validate_repository_in_scope({"repositories": ["org/repo"]}, "org", "secret-repo")


def test_ssrf_destination_policy() -> None:
    pub_resolver = lambda _h, _p: ["93.184.216.34"]  # noqa: E731
    meta_resolver = lambda _h, _p: ["169.254.169.254"]  # noqa: E731
    priv_resolver = lambda _h, _p: ["10.0.0.5"]  # noqa: E731

    settings = _settings()
    assert (
        validate_connector_url("https://prom.example.com/", settings, resolver=pub_resolver)
        == "https://prom.example.com"
    )
    with pytest.raises(ValidationAppError, match="http://"):
        validate_connector_url("http://prom.example.com", settings, resolver=pub_resolver)
    with pytest.raises(ValidationAppError, match="userinfo"):
        validate_connector_url(
            "https://user:pass@prom.example.com", settings, resolver=pub_resolver
        )
    with pytest.raises(ValidationAppError, match="SSRF"):
        validate_connector_url("https://meta.example.com", settings, resolver=meta_resolver)
    with pytest.raises(ValidationAppError, match="SSRF"):
        validate_connector_url("https://internal.local", settings, resolver=priv_resolver)

    dev_settings = _settings(
        connector_allow_http_dev=True,
        connector_allowed_private_hosts=["prometheus"],
    )
    assert (
        validate_connector_url("http://prometheus:9090", dev_settings, resolver=priv_resolver)
        == "http://prometheus:9090"
    )


async def test_resilient_http_client_security_and_errors() -> None:
    settings = _settings(connector_max_retries=0)

    def _redirect(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    async with ResilientConnectorHttpClient(
        base_url="https://api.example.com",
        settings=settings,
        headers={"Authorization": "Bearer secret"},
        transport=httpx.MockTransport(_redirect),
    ) as client:
        with pytest.raises(ConnectorError) as exc:
            await client.get_json("/test")
        assert exc.value.code == "connector_redirect_blocked"

    for status_code, expected_code in (
        (401, "auth_failure"),
        (403, "permission_failure"),
        (429, "rate_limited"),
        (503, "provider_unavailable"),
        (404, "provider_request_error"),
    ):
        async with ResilientConnectorHttpClient(
            base_url="https://api.example.com",
            settings=settings,
            transport=httpx.MockTransport(
                lambda _r, sc=status_code: httpx.Response(sc, text="err")
            ),
        ) as client:
            with pytest.raises(ConnectorError) as exc:
                await client.get_json("/test")
            assert exc.value.code == expected_code

    async with ResilientConnectorHttpClient(
        base_url="https://api.example.com",
        settings=settings,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, content=json.dumps({"blob": "x" * 2048}))
        ),
    ) as client:
        with pytest.raises(ConnectorError) as exc:
            await client.get_json("/big")
        assert exc.value.code == "response_too_large"

    async with ResilientConnectorHttpClient(
        base_url="https://api.example.com",
        settings=settings,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="not-json")),
    ) as client:
        with pytest.raises(ConnectorError) as exc:
            await client.get_json("/bad")
        assert exc.value.code == "malformed_response"

    # Retries on transient timeout/transport errors and respects Retry-After.
    retry_settings = _settings(connector_max_retries=1)
    attempts = {"n": 0}

    def _flaky_429(_r: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"ok": True})

    async with ResilientConnectorHttpClient(
        base_url="https://api.example.com",
        settings=retry_settings,
        transport=httpx.MockTransport(_flaky_429),
    ) as client:
        assert await client.get_json("/retry") == {"ok": True}
    assert attempts["n"] == 2

    def _timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    async with ResilientConnectorHttpClient(
        base_url="https://api.example.com",
        settings=settings,
        transport=httpx.MockTransport(_timeout),
    ) as client:
        with pytest.raises(ConnectorError) as exc:
            await client.get_json("/slow")
        assert exc.value.code == "connector_timeout"

    def _conn_err(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with ResilientConnectorHttpClient(
        base_url="https://api.example.com",
        settings=settings,
        transport=httpx.MockTransport(_conn_err),
    ) as client:
        with pytest.raises(ConnectorError) as exc:
            await client.get_json("/down")
        assert exc.value.code == "connector_unreachable"
