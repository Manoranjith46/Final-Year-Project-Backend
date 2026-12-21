"""Read-only GitHub REST API connector (GET repos, commits, deployments only)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.contracts import (
    ConnectionTestResult,
    ConnectionTestStatus,
    IntegrationContext,
    NormalizedCommitRecord,
    NormalizedDeploymentRecord,
    ProviderCapability,
    ProviderDescriptor,
)
from ev_masre_core.integrations.http_client import ConnectorError, ResilientConnectorHttpClient
from ev_masre_core.integrations.permissions import (
    ReadPermission,
    check_read_permission,
    validate_repository_in_scope,
)
from ev_masre_core.observability.logging import scrub_secrets

GITHUB_DESCRIPTOR = ProviderDescriptor(
    provider_type="github",
    display_name="GitHub",
    description="Strictly read-only GitHub REST API connector.",
    capabilities=[
        ProviderCapability.CONNECTION_TEST,
        ProviderCapability.GIT_COMMITS,
        ProviderCapability.DEPLOYMENTS_READ,
        ProviderCapability.RESOURCE_METADATA,
    ],
    supported_auth_types=["none", "bearer_token"],
    required_read_permissions=[ReadPermission.GIT_READ.value],
)


def _github_headers(credentials: dict[str, Any]) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = credentials.get("bearer_token") or credentials.get("token")
    if isinstance(token, str) and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def _map_status(code: str) -> ConnectionTestStatus:
    return {
        "auth_failure": ConnectionTestStatus.AUTH_FAILURE,
        "permission_failure": ConnectionTestStatus.PERMISSION_FAILURE,
        "connector_timeout": ConnectionTestStatus.TIMEOUT,
        "connector_unreachable": ConnectionTestStatus.UNREACHABLE,
    }.get(code, ConnectionTestStatus.PROVIDER_UNAVAILABLE)


class GitHubConnector:
    """Strictly GET-only GitHub connector scoped to registered repositories."""

    provider_type = "github"
    capabilities = frozenset(GITHUB_DESCRIPTOR.capabilities)

    def __init__(
        self,
        context: IntegrationContext,
        credentials: dict[str, Any],
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize GitHub connector."""
        self._context = context
        self._http = ResilientConnectorHttpClient(
            base_url=context.endpoint_url,
            settings=settings,
            headers=_github_headers(credentials),
            transport=transport,
        )

    async def test_connection(self) -> ConnectionTestResult:
        """Probe the first configured repository (or ``/meta``) read-only."""
        start = time.perf_counter()
        repos = self._context.scoped_resources.get("repositories") or []
        probe_path = f"/repos/{repos[0]}" if repos else "/meta"
        try:
            payload = await self._http.get_json(probe_path)
        except ConnectorError as exc:
            return ConnectionTestResult(
                status=_map_status(exc.code),
                message=exc.message,
                checked_at=datetime.now(tz=UTC),
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
        if not isinstance(payload, dict):
            return ConnectionTestResult(
                status=ConnectionTestStatus.PROVIDER_UNAVAILABLE,
                message="GitHub returned an unexpected response.",
                checked_at=datetime.now(tz=UTC),
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
        return ConnectionTestResult(
            status=ConnectionTestStatus.VERIFIED,
            message="GitHub read-only access verified.",
            checked_at=datetime.now(tz=UTC),
            latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            verified_capabilities=[
                ProviderCapability.CONNECTION_TEST,
                ProviderCapability.GIT_COMMITS,
                ProviderCapability.RESOURCE_METADATA,
            ],
        )

    async def list_commits(
        self,
        *,
        owner: str,
        repo: str,
        since: datetime | None = None,
        until: datetime | None = None,
        per_page: int = 30,
    ) -> list[NormalizedCommitRecord]:
        """List normalized commit metadata strictly within scoped repository."""
        check_read_permission(self._context.permissions_scope, ReadPermission.GIT_READ)
        validate_repository_in_scope(self._context.scoped_resources, owner, repo)
        params: dict[str, Any] = {"per_page": max(1, min(per_page, 50))}
        if since is not None:
            params["since"] = since.isoformat()
        if until is not None:
            params["until"] = until.isoformat()

        data = await self._http.get_json(f"/repos/{owner}/{repo}/commits", params=params)
        if not isinstance(data, list):
            raise ConnectorError("Malformed GitHub commits response.", code="malformed_response")

        records: list[NormalizedCommitRecord] = []
        for item in data:
            sha = str(item.get("sha", ""))
            commit_info = item.get("commit") or {}
            author_info = commit_info.get("author") or {}
            raw_date = author_info.get("date")
            ts = (
                datetime.fromisoformat(str(raw_date).replace("Z", "+00:00"))
                if raw_date
                else datetime.now(tz=UTC)
            )
            records.append(
                NormalizedCommitRecord(
                    provider="github",
                    repository=f"{owner}/{repo}",
                    sha=sha,
                    timestamp=ts,
                    message=scrub_secrets(str(commit_info.get("message", ""))),
                    author=str(author_info.get("name")) if author_info.get("name") else None,
                    provenance_ref=f"github:{owner}/{repo}:{sha}",
                )
            )
        return records

    async def list_deployments(
        self,
        *,
        owner: str,
        repo: str,
        per_page: int = 20,
    ) -> list[NormalizedDeploymentRecord]:
        """List normalized read-only deployment metadata."""
        check_read_permission(self._context.permissions_scope, ReadPermission.DEPLOYMENTS_READ)
        validate_repository_in_scope(self._context.scoped_resources, owner, repo)
        data = await self._http.get_json(
            f"/repos/{owner}/{repo}/deployments",
            params={"per_page": max(1, min(per_page, 50))},
        )
        if not isinstance(data, list):
            raise ConnectorError(
                "Malformed GitHub deployments response.", code="malformed_response"
            )
        records: list[NormalizedDeploymentRecord] = []
        for item in data:
            dep_id = str(item.get("id", ""))
            raw_date = item.get("created_at")
            ts = (
                datetime.fromisoformat(str(raw_date).replace("Z", "+00:00"))
                if raw_date
                else datetime.now(tz=UTC)
            )
            records.append(
                NormalizedDeploymentRecord(
                    provider="github",
                    repository=f"{owner}/{repo}",
                    deployment_id=dep_id,
                    environment=str(item.get("environment")) if item.get("environment") else None,
                    ref=str(item.get("ref")) if item.get("ref") else None,
                    timestamp=ts,
                    provenance_ref=f"github:{owner}/{repo}:deployment:{dep_id}",
                )
            )
        return records

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._http.aclose()


def build_github_connector(
    context: IntegrationContext,
    credentials: dict[str, Any],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> GitHubConnector:
    """Factory function registered in :class:`ProviderRegistry`."""
    return GitHubConnector(context, credentials, settings, transport=transport)
