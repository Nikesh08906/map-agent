"""SSRF guard for fetching user- or model-supplied URLs.

A URL is fetched only if: the scheme is http(s); there are no credentials in it; the port is
80/443 (or the scheme default); and **every** address its host resolves to is public (not
loopback, private, link-local, CGNAT, multicast, reserved or unspecified, including IPv6 ULA
and IPv4-mapped forms). The connection then goes to the checked address itself, with the
original host name used for TLS (SNI and certificate check) and the Host header, so a DNS
answer that changes between check and connect (rebinding) can't redirect it. Redirects are
followed manually and every hop is checked again.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

ALLOWED_PORTS = frozenset({80, 443})
CGNAT = ipaddress.ip_network("100.64.0.0/10")

Resolver = Callable[[str, int], Awaitable[list[str]]]


class BlockedURLError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class CheckedURL:
    url: str  # normalised original URL
    host: str
    port: int
    address: str  # the public IP to connect to

    @property
    def default_port(self) -> int:
        return 443 if self.url.startswith("https:") else 80

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == self.default_port else f"{host}:{self.port}"

    @property
    def pinned_url(self) -> str:
        """The URL with the host replaced by the checked IP (IPv6 in brackets)."""
        parts = urlsplit(self.url)
        ip = f"[{self.address}]" if ":" in self.address else self.address
        netloc = ip if self.port == self.default_port else f"{ip}:{self.port}"
        return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


async def default_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    return sorted({str(info[4][0]) for info in infos})


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address) and ip in CGNAT:
        return False
    return ip.is_global and not ip.is_multicast


async def check_url(url: str, resolver: Resolver = default_resolver) -> CheckedURL:
    if len(url) > 2048:
        raise BlockedURLError("URL is too long")
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise BlockedURLError("only http and https URLs can be fetched")
    if parts.username is not None or parts.password is not None:
        raise BlockedURLError("URLs with credentials are not allowed")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise BlockedURLError("URL has no host")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise BlockedURLError("invalid port") from None
    if port not in ALLOWED_PORTS:
        raise BlockedURLError("only ports 80 and 443 are allowed")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [str(literal)]
    else:
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise BlockedURLError("internal host names are not allowed")
        try:
            addresses = await resolver(host, port)
        except OSError:
            raise BlockedURLError("host name could not be resolved") from None
    if not addresses:
        raise BlockedURLError("host name could not be resolved")
    blocked = [a for a in addresses if not is_public(a)]
    if blocked:
        raise BlockedURLError("the host resolves to a private or reserved address")
    path = parts.path or "/"
    normalised = urlunsplit((parts.scheme, parts.netloc.lower(), path, parts.query, ""))
    return CheckedURL(url=normalised, host=host, port=port, address=addresses[0])
