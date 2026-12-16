"""URL validation and SSRF protection helpers for outbound collectors."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


class UnsafeURLError(ValueError):
    """Raised when a URL points to a disallowed scheme or private/internal network."""


def _check_ip(ip_text: str) -> None:
    try:
        address = ipaddress.ip_address(ip_text)
    except ValueError as exc:
        raise UnsafeURLError(f"Invalid IP address: {ip_text}") from exc
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    ):
        raise UnsafeURLError("URL resolves to a non-public IP address")


def validate_public_url(url: str) -> str:
    """Validate URL scheme, hostname, and literal IP without DNS lookups."""

    cleaned = url.strip()
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise UnsafeURLError("Only http and https URLs are allowed")
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL must include a hostname")
    if parts.username or parts.password:
        raise UnsafeURLError("URL credentials are not allowed")
    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeURLError("Internal or local hostnames are not allowed")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        _check_ip(host)
    return cleaned


async def validate_public_url_async(url: str, *, resolve_dns: bool = True) -> str:
    """Validate URL and optionally verify all resolved DNS addresses are public."""

    cleaned = validate_public_url(url)
    if not resolve_dns:
        return cleaned
    host = (urlsplit(cleaned).hostname or "").strip().lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        return cleaned
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None, type=socket.SOCK_STREAM)
    except OSError:
        # Let the HTTP client surface DNS connectivity errors cleanly.
        return cleaned
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            _check_ip(str(sockaddr[0]))
    return cleaned


__all__ = ["UnsafeURLError", "validate_public_url", "validate_public_url_async"]
