"""Outbound HTTP to URLs chosen by the owner (RSS feeds, MCP servers): SSRF guard.

Every hop of a request is checked before anything is sent:

- the URL must be http(s) (plain http only when allowed), with a host and without
  credentials;
- the host is resolved once and **every** address must be globally routable (no
  loopback, private, link-local, CGNAT, multicast or reserved ranges; IPv4 embedded in
  IPv6 is unwrapped first). Hosts on ``allow_hosts`` skip this check (operator choice,
  e.g. an intranet feed; also used by tests and E2E);
- the connection goes to the checked address (the URL is rewritten to the IP; ``Host``
  and TLS SNI keep the name, and the certificate is verified against the name), so DNS
  rebinding between the check and the connection is impossible;
- redirects are followed by hand (at most ``max_redirects``), each target checked again;
- the body is read in chunks and cut off at ``max_bytes`` (after decompression), the
  whole exchange has one deadline, and proxy settings from the environment are ignored.

A fresh client per request: a pooled connection pinned to one name must never carry a
request for another name that resolves to the same address.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx2

Resolver = Callable[[str, int], Awaitable[list[str]]]

REDIRECTS = frozenset({301, 302, 303, 307, 308})
MAX_URL_CHARS = 2048
USER_AGENT = "SimAI (self-hosted personal assistant)"
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")


class OutboundError(Exception):
    """A request that was refused or failed. ``code`` is safe to store and show."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


async def system_resolve(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def address_allowed(value: str) -> bool:
    """True only for globally routable unicast addresses."""
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded: ipaddress.IPv4Address | None = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and ip.teredo is not None:
            embedded = ip.teredo[1]
        if embedded is None and ip in _NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            return address_allowed(str(embedded))
    return ip.is_global and not ip.is_multicast


@dataclass(frozen=True, slots=True)
class OutboundPolicy:
    allow_http: bool = False
    allow_hosts: frozenset[str] = frozenset()
    max_bytes: int = 2 * 1024 * 1024
    timeout_seconds: float = 10.0
    max_redirects: int = 3


@dataclass(frozen=True, slots=True)
class Response:
    url: str  # final URL after redirects
    status: int
    headers: Mapping[str, str]
    content: bytes = field(repr=False)

    @property
    def media_type(self) -> str:
        return self.headers.get("content-type", "").split(";", 1)[0].strip().lower()


@dataclass(frozen=True, slots=True)
class _Target:
    url: str
    host: str
    port: int
    scheme: str


class NetGuard:
    def __init__(
        self,
        policy: OutboundPolicy,
        *,
        resolver: Resolver = system_resolve,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.policy = policy
        self._resolve = resolver
        self._transport = transport

    def check_url(self, url: str) -> _Target:
        """Syntax checks only (no DNS)."""
        if len(url) > MAX_URL_CHARS:
            raise OutboundError("invalid_url", "too long")
        try:
            parts = urlsplit(url.strip())
            port = parts.port
        except ValueError as exc:
            raise OutboundError("invalid_url", "unparsable") from exc
        scheme = parts.scheme.lower()
        if scheme not in {"http", "https"}:
            raise OutboundError("scheme_not_allowed", scheme or "none")
        if scheme == "http" and not self.policy.allow_http:
            raise OutboundError("scheme_not_allowed", "https is required")
        if parts.username is not None or parts.password is not None:
            raise OutboundError("invalid_url", "credentials in URL")
        host = (parts.hostname or "").rstrip(".").lower()
        if not host:
            raise OutboundError("invalid_url", "no host")
        return _Target(
            url=url.strip(),
            host=host,
            port=port or (443 if scheme == "https" else 80),
            scheme=scheme,
        )

    async def _addresses(self, target: _Target) -> list[str]:
        if _is_ip(target.host):
            addresses = [target.host]
        else:
            try:
                addresses = await self._resolve(target.host, target.port)
            except OSError as exc:
                raise OutboundError("dns_failed", target.host) from exc
            if not addresses:
                raise OutboundError("dns_failed", target.host)
        if target.host not in self.policy.allow_hosts and not all(
            address_allowed(a) for a in addresses
        ):
            raise OutboundError("blocked_address", target.host)
        return addresses

    async def fetch(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        accept_types: frozenset[str] | None = None,
        follow_redirects: bool = True,
    ) -> Response:
        """One request (plus redirects) under the policy. Raises ``OutboundError``."""
        try:
            async with asyncio.timeout(self.policy.timeout_seconds):
                return await self._fetch(
                    method, url, headers or {}, content, accept_types, follow_redirects
                )
        except TimeoutError as exc:
            raise OutboundError("timeout") from exc

    async def _fetch(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        content: bytes | None,
        accept_types: frozenset[str] | None,
        follow_redirects: bool,
    ) -> Response:
        target = self.check_url(url)
        for _ in range(self.policy.max_redirects + 1):
            response = await self._send(target, method, headers, content)
            location = response.headers.get("location")
            if follow_redirects and response.status in REDIRECTS and location:
                target = self.check_url(urljoin(target.url, location))
                if response.status == 303 or (response.status in {301, 302} and method == "POST"):
                    method, content = "GET", None
                continue
            ok = 200 <= response.status < 300
            if accept_types is not None and ok and response.media_type not in accept_types:
                raise OutboundError("unexpected_content_type", response.media_type or "none")
            return response
        raise OutboundError("too_many_redirects")

    async def _send(
        self, target: _Target, method: str, headers: Mapping[str, str], content: bytes | None
    ) -> Response:
        address = (await self._addresses(target))[0]
        parts = urlsplit(target.url)
        ip_host = f"[{address}]" if ":" in address else address
        default_port = 443 if target.scheme == "https" else 80
        netloc = ip_host if target.port == default_port else f"{ip_host}:{target.port}"
        pinned = parts._replace(netloc=netloc).geturl()
        name = f"[{target.host}]" if ":" in target.host else target.host
        host_header = name if target.port == default_port else f"{name}:{target.port}"
        request_headers = {"user-agent": USER_AGENT, **headers, "host": host_header}
        # TLS: SNI and certificate check use the name, not the pinned address.
        extensions = (
            {"sni_hostname": target.host}
            if target.scheme == "https" and not _is_ip(target.host)
            else {}
        )
        timeout = httpx2.Timeout(self.policy.timeout_seconds)
        try:
            async with httpx2.AsyncClient(
                transport=self._transport, trust_env=False, timeout=timeout
            ) as client:
                request = client.build_request(
                    method, pinned, headers=request_headers, content=content, extensions=extensions
                )
                upstream = await client.send(request, stream=True)
                try:
                    body = bytearray()
                    async for chunk in upstream.aiter_bytes():
                        body += chunk
                        if len(body) > self.policy.max_bytes:
                            raise OutboundError("too_large")
                finally:
                    await upstream.aclose()
        except httpx2.TimeoutException as exc:
            raise OutboundError("timeout") from exc
        except httpx2.HTTPError as exc:
            raise OutboundError("connect_failed", type(exc).__name__) from exc
        return Response(
            url=target.url,
            status=upstream.status_code,
            headers={k.lower(): v for k, v in upstream.headers.items()},
            content=bytes(body),
        )
