"""Provider registry, connector protocol, and factory."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import httpx

from ev_masre_core.config.settings import Settings
from ev_masre_core.integrations.contracts import (
    ConnectionTestResult,
    IntegrationContext,
    ProviderCapability,
    ProviderDescriptor,
)
from ev_masre_core.shared.errors import ConflictError, ValidationAppError


@runtime_checkable
class ConnectorProtocol(Protocol):
    """Common async lifecycle & probe contract for all read-only connectors."""

    provider_type: str
    capabilities: frozenset[ProviderCapability]

    async def test_connection(self) -> ConnectionTestResult:
        """Execute a bounded read-only probe verifying connectivity & capability."""

    async def aclose(self) -> None:
        """Release underlying HTTP resources."""


ConnectorBuilder = Callable[
    [IntegrationContext, dict[str, Any], Settings, httpx.AsyncBaseTransport | None],
    ConnectorProtocol,
]


class ProviderRegistry:
    """Explicit registry of implemented, read-only connector providers."""

    def __init__(self) -> None:
        """Initialize an empty provider registry."""
        self._descriptors: dict[str, ProviderDescriptor] = {}
        self._builders: dict[str, ConnectorBuilder] = {}

    def register(
        self,
        descriptor: ProviderDescriptor,
        builder: ConnectorBuilder,
    ) -> None:
        """Register a provider descriptor and factory (rejects duplicates)."""
        key = descriptor.provider_type.strip().lower()
        if key in self._descriptors:
            raise ConflictError(
                f"Provider '{key}' is already registered.",
                code="duplicate_provider",
            )
        self._descriptors[key] = descriptor
        self._builders[key] = builder

    def list_providers(self) -> list[ProviderDescriptor]:
        """Return descriptors for all implemented providers."""
        return [self._descriptors[k] for k in sorted(self._descriptors)]

    def get_descriptor(self, provider_type: str) -> ProviderDescriptor:
        """Return descriptor for ``provider_type`` or raise normalized error."""
        key = provider_type.strip().lower()
        descriptor = self._descriptors.get(key)
        if descriptor is None:
            raise ValidationAppError(
                f"Unsupported provider type '{provider_type}'.",
                code="unsupported_provider",
            )
        return descriptor

    def require_capability(self, provider_type: str, capability: ProviderCapability) -> None:
        """Ensure a provider declares ``capability``."""
        desc = self.get_descriptor(provider_type)
        if capability not in desc.capabilities:
            raise ValidationAppError(
                f"Provider '{desc.provider_type}' does not support '{capability.value}'.",
                code="unsupported_capability",
            )

    def create(
        self,
        context: IntegrationContext,
        credentials: dict[str, Any],
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> ConnectorProtocol:
        """Instantiate a configured connector for ``context``."""
        key = context.provider_type.strip().lower()
        builder = self._builders.get(key)
        if builder is None:
            raise ValidationAppError(
                f"Unsupported provider type '{context.provider_type}'.",
                code="unsupported_provider",
            )
        return builder(context, credentials, settings, transport)
