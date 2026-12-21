"""Deterministic HTTP fixture tests for Prometheus, Loki, and GitHub connectors."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from ev_masre_core.config import Environment, Settings
from ev_masre_core.integrations.connectors.github import GitHubConnector
from ev_masre_core.integrations.connectors.loki import LokiConnector
from ev_masre_core.integrations.connectors.prometheus import PrometheusConnector
from ev_masre_core.integrations.contracts import ConnectionTestStatus, IntegrationContext
from ev_masre_core.shared.errors import ForbiddenError


def _ctx(provider: str, url: str, **kwargs: object) -> IntegrationContext:
    return IntegrationContext(
        workspace_id=uuid4(),
        integration_id=uuid4(),
        provider_type=provider,
        endpoint_url=url,
        **kwargs,  # type: ignore[arg-type]
    )


def _settings() -> Settings:
    return Settings(environment=Environment.TEST, connector_max_retries=0)


async def test_prometheus_connector_probe_and_scoped_query() -> None:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/query":
            return httpx.Response(200, json={"status": "success", "data": {"result": []}})
        if req.url.path == "/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "result": [
                            {
                                "metric": {"service": "checkout-api"},
                                "values": [[now.timestamp(), "123.5"]],
                            }
                        ]
                    },
                },
            )
        return httpx.Response(404)

    ctx = _ctx(
        "prometheus",
        "https://prom.example.com",
        permissions_scope={"read": ["metrics:read"]},
        scoped_resources={"services": ["checkout-api"]},
    )
    conn = PrometheusConnector(
        ctx, {"bearer_token": "tok"}, _settings(), transport=httpx.MockTransport(_handler)
    )
    try:
        probe = await conn.test_connection()
        assert probe.status is ConnectionTestStatus.VERIFIED
        samples = await conn.query_range(
            metric_name="http_request_duration_ms",
            service="checkout-api",
            start=now - timedelta(minutes=5),
            end=now,
        )
        assert len(samples) == 1
        assert samples[0].value == 123.5
        assert samples[0].provider == "prometheus"

        with pytest.raises(ForbiddenError):
            await conn.query_range(
                metric_name="http_request_duration_ms",
                service="other-service",
                start=now - timedelta(minutes=5),
                end=now,
            )
    finally:
        await conn.aclose()


async def test_loki_connector_probe_logs_and_redaction() -> None:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("X-Scope-OrgID") == "tenant-alpha"
        if req.url.path == "/loki/api/v1/labels":
            return httpx.Response(200, json={"status": "success", "data": ["service"]})
        if req.url.path == "/loki/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "result": [
                            {
                                "stream": {"service": "checkout-api", "level": "error"},
                                "values": [
                                    [
                                        str(int(now.timestamp() * 1_000_000_000)),
                                        "failed with password=DoNotLeakPassword",
                                    ]
                                ],
                            }
                        ]
                    },
                },
            )
        return httpx.Response(404)

    ctx = _ctx(
        "loki",
        "https://loki.example.com",
        config={"tenant_id": "tenant-alpha"},
        permissions_scope={"read": ["logs:read"]},
        scoped_resources={"services": ["checkout-api"]},
    )
    conn = LokiConnector(
        ctx, {"bearer_token": "tok"}, _settings(), transport=httpx.MockTransport(_handler)
    )
    try:
        assert (await conn.test_connection()).status is ConnectionTestStatus.VERIFIED
        logs = await conn.query_logs(
            service="checkout-api",
            start=now - timedelta(minutes=5),
            end=now,
        )
        assert len(logs) == 1
        assert "DoNotLeakPassword" not in logs[0].message
        assert "[REDACTED]" in logs[0].message
    finally:
        await conn.aclose()


async def test_github_connector_probe_commits_and_deployments() -> None:
    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.method == "GET"
        if req.url.path == "/repos/org/checkout":
            return httpx.Response(200, json={"id": 1, "full_name": "org/checkout"})
        if req.url.path == "/repos/org/checkout/commits":
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "abc123",
                        "commit": {
                            "message": "Update timeout token=SecretCommitTok",
                            "author": {"name": "Alice", "date": "2026-12-20T11:55:00Z"},
                        },
                    }
                ],
            )
        if req.url.path == "/repos/org/checkout/deployments":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 99,
                        "environment": "prod",
                        "ref": "v1.2.3",
                        "created_at": "2026-12-20T11:50:00Z",
                    }
                ],
            )
        return httpx.Response(404)

    ctx = _ctx(
        "github",
        "https://api.github.com",
        permissions_scope={"read": ["git:read", "deployments:read"]},
        scoped_resources={"repositories": ["org/checkout"]},
    )
    conn = GitHubConnector(
        ctx, {"bearer_token": "gh_tok"}, _settings(), transport=httpx.MockTransport(_handler)
    )
    try:
        assert (await conn.test_connection()).status is ConnectionTestStatus.VERIFIED
        commits = await conn.list_commits(owner="org", repo="checkout")
        assert len(commits) == 1
        assert commits[0].sha == "abc123"
        assert "SecretCommitTok" not in commits[0].message
        deps = await conn.list_deployments(owner="org", repo="checkout")
        assert len(deps) == 1
        assert deps[0].deployment_id == "99"

        with pytest.raises(ForbiddenError):
            await conn.list_commits(owner="org", repo="other-repo")
    finally:
        await conn.aclose()
