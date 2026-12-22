"""Outbound URL safety checks.

Remote fetching is allowed only to public addresses. Loopback, private, link-local
(including cloud metadata services), multicast, reserved and unspecified addresses are
rejected, as are non-HTTP schemes and credentials embedded in URLs.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

Resolver = Callable[[str], list[str]]

BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata", "instance-data"}


class UnsafeURLError(ValueError):
    pass


class ResolutionError(UnsafeURLError):
    """DNS lookup failed. Temporary for collectors; still unsafe for validation."""


def system_resolver(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ResolutionError(f"cannot resolve host {host!r}") from exc
    return sorted({str(info[4][0]) for info in infos})


def is_public_ip(value: str) -> bool:
    ip = ipaddress.ip_address(value)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def check_url_syntax(url: str) -> str:
    """Return the hostname of an absolute http(s) URL without credentials."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise UnsafeURLError("only http and https URLs are allowed")
    if parts.username or parts.password:
        raise UnsafeURLError("URLs with credentials are not allowed")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeURLError("URL has no host")
    if host in BLOCKED_HOSTNAMES or host.endswith(".localhost") or host.endswith(".internal"):
        raise UnsafeURLError(f"host {host!r} is not allowed")
    return host


def check_public_destination(url: str, resolver: Resolver = system_resolver) -> str:
    """Raise UnsafeURLError unless every address the host resolves to is public."""
    host = check_url_syntax(url)
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        addresses = resolver(host)
    if not addresses:
        raise UnsafeURLError(f"host {host!r} has no addresses")
    for address in addresses:
        if not is_public_ip(address):
            raise UnsafeURLError(f"host {host!r} resolves to a non-public address")
    return host
