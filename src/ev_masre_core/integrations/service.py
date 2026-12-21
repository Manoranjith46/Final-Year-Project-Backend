"""Integration management service: CRUD, encryption, rotation, testing, audit."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.contracts import (
    ConnectionTestResult,
    ConnectionTestStatus,
    IntegrationContext,
)
from ev_masre_core.integrations.credentials import CredentialCipher
from ev_masre_core.integrations.network import IpResolver, validate_connector_url
from ev_masre_core.integrations.permissions import (
    ALL_ACTION_PERMISSIONS,
    ALL_READ_PERMISSIONS,
)
from ev_masre_core.integrations.registry import ProviderRegistry
from ev_masre_core.persistence.enums import AuditOutcome, IntegrationHealthStatus
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.integrations import Integration, IntegrationCredential
from ev_masre_core.persistence.models.workflow import AuditEvent
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.context import get_correlation_id, get_request_id
from ev_masre_core.shared.errors import ValidationAppError


def _int_audit(
    *,
    workspace_id: UUID,
    actor_id: UUID,
    action: str,
    integration_id: UUID,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    metadata: dict[str, object] | None = None,
) -> AuditEvent:
    req_id = get_request_id()
    return AuditEvent(
        workspace_id=workspace_id,
        actor_type="user",
        actor_id=actor_id,
        action=action,
        resource_type="integration",
        resource_id=integration_id,
        request_id=req_id,
        correlation_id=get_correlation_id() or req_id or uuid4().hex,
        outcome=outcome.value,
        event_metadata=metadata or {},
        occurred_at=datetime.now(tz=UTC),
    )


def _validate_permissions_scope(permissions_scope: dict[str, Any]) -> dict[str, Any]:
    read_perms = list(permissions_scope.get("read", []))
    action_perms = list(permissions_scope.get("action", []))
    for perm in read_perms:
        if perm not in ALL_READ_PERMISSIONS:
            raise ValidationAppError(
                f"Unknown read permission '{perm}'.",
                code="invalid_permission",
            )
    for perm in action_perms:
        if perm not in ALL_ACTION_PERMISSIONS:
            raise ValidationAppError(
                f"Unknown action permission '{perm}'.",
                code="invalid_permission",
            )
    return {"read": read_perms, "action": action_perms}


def _health_from_test_status(status: ConnectionTestStatus) -> IntegrationHealthStatus:
    if status is ConnectionTestStatus.VERIFIED:
        return IntegrationHealthStatus.HEALTHY
    if status in {
        ConnectionTestStatus.AUTH_FAILURE,
        ConnectionTestStatus.PERMISSION_FAILURE,
        ConnectionTestStatus.INVALID_CONFIG,
    }:
        return IntegrationHealthStatus.DEGRADED
    return IntegrationHealthStatus.UNAVAILABLE


class IntegrationService:
    """Coordinates integration persistence, encryption, SSRF validation, and probes."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: ProviderRegistry,
        cipher: CredentialCipher,
        resolver: IpResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize integration service with injected dependencies."""
        self._settings = settings
        self._registry = registry
        self._cipher = cipher
        self._resolver = resolver
        self._transport = transport

    async def create_integration(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        workspace_id: UUID,
        project_id: UUID | None,
        provider_type: str,
        name: str,
        endpoint_url: str,
        config: dict[str, Any],
        permissions_scope: dict[str, Any],
        scoped_resources: dict[str, Any],
        credentials: dict[str, Any] | None,
    ) -> Integration:
        """Register an integration with validated URL, scope, and encrypted creds."""
        desc = self._registry.get_descriptor(provider_type)
        validated_url = validate_connector_url(
            endpoint_url, self._settings, resolver=self._resolver
        )
        normalized_perms = _validate_permissions_scope(permissions_scope)

        integration = Integration(
            id=uuid4(),
            workspace_id=workspace_id,
            project_id=project_id,
            provider_type=desc.provider_type,
            name=name.strip(),
            endpoint_url=validated_url,
            is_enabled=True,
            config=config,
            permissions_scope=normalized_perms,
            scoped_resources=scoped_resources,
            health_status=IntegrationHealthStatus.UNKNOWN.value,
        )
        await uow.integrations.add(integration)

        if credentials:
            blob = self._cipher.encrypt(
                workspace_id=workspace_id,
                integration_id=integration.id,
                credential_payload=credentials,
            )
            await uow.integration_credentials.add(
                IntegrationCredential(
                    workspace_id=workspace_id,
                    integration_id=integration.id,
                    credential_ref=f"cred:{integration.id}:{blob.key_version}",
                    key_version=blob.key_version,
                    ciphertext=blob.ciphertext,
                    nonce=blob.nonce,
                    aad_hash=blob.aad_hash,
                )
            )

        await uow.audit.append(
            _int_audit(
                workspace_id=workspace_id,
                actor_id=actor.id,
                action="integration.create",
                integration_id=integration.id,
                metadata={"provider_type": desc.provider_type},
            )
        )
        await uow.commit()
        return integration

    async def update_integration(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        integration: Integration,
        name: str | None,
        endpoint_url: str | None,
        is_enabled: bool | None,
        config: dict[str, Any] | None,
        permissions_scope: dict[str, Any] | None,
        scoped_resources: dict[str, Any] | None,
    ) -> Integration:
        """Update integration config and reset health status on endpoint/scope change."""
        if name is not None:
            integration.name = name.strip()
        if endpoint_url is not None:
            integration.endpoint_url = validate_connector_url(
                endpoint_url, self._settings, resolver=self._resolver
            )
            integration.health_status = IntegrationHealthStatus.UNKNOWN.value
        if is_enabled is not None:
            integration.is_enabled = is_enabled
        if config is not None:
            integration.config = config
        if permissions_scope is not None:
            integration.permissions_scope = _validate_permissions_scope(permissions_scope)
        if scoped_resources is not None:
            integration.scoped_resources = scoped_resources

        await uow.audit.append(
            _int_audit(
                workspace_id=integration.workspace_id,
                actor_id=actor.id,
                action="integration.update",
                integration_id=integration.id,
            )
        )
        await uow.commit()
        return integration

    async def disable_integration(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        integration: Integration,
    ) -> None:
        """Disable/archive integration without cascading historical evidence/audits."""
        integration.is_enabled = False
        await uow.audit.append(
            _int_audit(
                workspace_id=integration.workspace_id,
                actor_id=actor.id,
                action="integration.archive",
                integration_id=integration.id,
            )
        )
        await uow.commit()

    async def rotate_credentials(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        integration: Integration,
        new_credentials: dict[str, Any],
    ) -> Integration:
        """Replace encrypted provider credentials locally (does not revoke upstream)."""
        blob = self._cipher.encrypt(
            workspace_id=integration.workspace_id,
            integration_id=integration.id,
            credential_payload=new_credentials,
        )
        now = datetime.now(tz=UTC)
        await uow.integration_credentials.add(
            IntegrationCredential(
                workspace_id=integration.workspace_id,
                integration_id=integration.id,
                credential_ref=f"cred:{integration.id}:{blob.key_version}:{int(now.timestamp())}",
                key_version=blob.key_version,
                ciphertext=blob.ciphertext,
                nonce=blob.nonce,
                aad_hash=blob.aad_hash,
                rotated_at=now,
            )
        )
        integration.health_status = IntegrationHealthStatus.UNKNOWN.value
        await uow.audit.append(
            _int_audit(
                workspace_id=integration.workspace_id,
                actor_id=actor.id,
                action="integration.credentials.rotate",
                integration_id=integration.id,
                metadata={"key_version": blob.key_version},
            )
        )
        await uow.commit()
        return integration

    async def test_connection(
        self,
        uow: UnitOfWork,
        *,
        actor: User,
        integration: Integration,
    ) -> ConnectionTestResult:
        """Decrypt scoped creds in memory, run bounded probe, persist status & audit."""
        if not integration.endpoint_url:
            raise ValidationAppError("Integration has no configured endpoint URL.")
        validated_url = validate_connector_url(
            integration.endpoint_url, self._settings, resolver=self._resolver
        )
        cred_row = await uow.integration_credentials.get_latest(
            workspace_id=integration.workspace_id,
            integration_id=integration.id,
        )
        creds: dict[str, Any] = {}
        if cred_row is not None:
            creds = self._cipher.decrypt(
                workspace_id=integration.workspace_id,
                integration_id=integration.id,
                key_version=cred_row.key_version,
                ciphertext=cred_row.ciphertext,
                nonce=cred_row.nonce,
                aad_hash=cred_row.aad_hash,
            )

        context = IntegrationContext(
            workspace_id=integration.workspace_id,
            integration_id=integration.id,
            project_id=integration.project_id,
            provider_type=integration.provider_type,
            endpoint_url=validated_url,
            config=integration.config,
            permissions_scope=integration.permissions_scope,
            scoped_resources=integration.scoped_resources,
        )
        connector = self._registry.create(context, creds, self._settings, transport=self._transport)
        try:
            result = await connector.test_connection()
        finally:
            await connector.aclose()

        integration.health_status = _health_from_test_status(result.status).value
        integration.last_checked_at = result.checked_at
        await uow.audit.append(
            _int_audit(
                workspace_id=integration.workspace_id,
                actor_id=actor.id,
                action="integration.test",
                integration_id=integration.id,
                outcome=(
                    AuditOutcome.SUCCESS
                    if result.status is ConnectionTestStatus.VERIFIED
                    else AuditOutcome.FAILURE
                ),
                metadata={"status": result.status.value},
            )
        )
        await uow.commit()
        return result
