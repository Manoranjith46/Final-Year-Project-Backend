"""Implemented read-only connector adapters and default registry builder."""

from ev_masre_core.integrations.connectors.github import (
    GITHUB_DESCRIPTOR,
    GitHubConnector,
    build_github_connector,
)
from ev_masre_core.integrations.connectors.loki import (
    LOKI_DESCRIPTOR,
    LokiConnector,
    build_loki_connector,
)
from ev_masre_core.integrations.connectors.prometheus import (
    PROMETHEUS_DESCRIPTOR,
    PrometheusConnector,
    build_prometheus_connector,
)
from ev_masre_core.integrations.registry import ProviderRegistry


def build_default_provider_registry() -> ProviderRegistry:
    """Register strictly the approved, implemented Phase 5 read-only connectors.

    Deferred providers (Grafana, Kubernetes, GCP, AWS, OTLP ingestion, webhooks)
    are intentionally NOT registered here so they are never falsely advertised.
    """
    registry = ProviderRegistry()
    registry.register(PROMETHEUS_DESCRIPTOR, build_prometheus_connector)
    registry.register(LOKI_DESCRIPTOR, build_loki_connector)
    registry.register(GITHUB_DESCRIPTOR, build_github_connector)
    return registry


__all__ = [
    "GITHUB_DESCRIPTOR",
    "LOKI_DESCRIPTOR",
    "PROMETHEUS_DESCRIPTOR",
    "GitHubConnector",
    "LokiConnector",
    "PrometheusConnector",
    "build_default_provider_registry",
    "build_github_connector",
    "build_loki_connector",
    "build_prometheus_connector",
]
