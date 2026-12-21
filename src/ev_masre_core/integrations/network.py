"""SSRF destination validation for external and allowlisted internal connectors."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

from ev_masre_core.config.settings import Settings
from ev_masre_core.shared.errors import ValidationAppError

_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("169.254.170.2"),
    }
)

IpResolver = Callable[[str, int | None], list[str]]


def _default_resolve(hostname: str, port: int | None) -> list[str]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    return list({str(item[4][0]) for item in infos})


def validate_connector_url(
    raw_url: str,
    settings: Settings,
    *,
    resolver: IpResolver | None = None,
    allowed_hosts: set[str] | None = None,
) -> str:
    """Validate scheme, absence of userinfo, host allowlist, and resolved IP safety.

    Blocks cloud metadata endpoints, loopback/link-local/RFC1918 destinations
    unless the hostname is explicitly listed in ``connector_allowed_private_hosts``.
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValidationAppError("Connector URL must not be empty.", code="invalid_connector_url")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValidationAppError(
            "Connector URL must use http or https scheme.",
            code="invalid_connector_url",
        )
    if scheme == "http" and not settings.connector_allow_http_dev:
        raise ValidationAppError(
            "Insecure http:// connector URLs are not permitted in this environment.",
            code="insecure_connector_url",
        )
    if parsed.username or parsed.password:
        raise ValidationAppError(
            "Connector URL must not contain embedded userinfo credentials.",
            code="invalid_connector_url",
        )
    hostname = parsed.hostname
    if not hostname:
        raise ValidationAppError(
            "Connector URL must contain a valid hostname.",
            code="invalid_connector_url",
        )

    host_lower = hostname.lower()
    if allowed_hosts is not None and host_lower not in {h.lower() for h in allowed_hosts}:
        raise ValidationAppError(
            "Connector host is not permitted for this provider.",
            code="disallowed_connector_host",
        )

    private_allowlist = {h.lower() for h in settings.connector_allowed_private_hosts}
    is_explicit_private = host_lower in private_allowlist

    resolve_fn = resolver or _default_resolve
    try:
        resolved_ips = resolve_fn(hostname, parsed.port)
    except OSError as exc:
        raise ValidationAppError(
            "Unable to resolve connector hostname.",
            code="connector_dns_error",
        ) from exc

    if not resolved_ips:
        raise ValidationAppError(
            "Connector hostname resolved to no addresses.",
            code="connector_dns_error",
        )

    for ip_str in resolved_ips:
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise ValidationAppError(
                "Connector hostname resolved to an invalid IP address.",
                code="connector_dns_error",
            ) from exc
        if addr in _METADATA_IPS or addr.is_link_local or addr.is_multicast or addr.is_unspecified:
            raise ValidationAppError(
                "Connector destination address is blocked by SSRF policy.",
                code="ssrf_blocked",
            )
        if (addr.is_loopback or addr.is_private or addr.is_reserved) and not is_explicit_private:
            raise ValidationAppError(
                "Private or loopback connector destination is blocked by SSRF policy.",
                code="ssrf_blocked",
            )

    return cleaned.rstrip("/")
