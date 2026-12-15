"""The API sees the real client address behind the reverse proxy (found in Phase 7).

Before: uvicorn believed X-Forwarded-For only from 127.0.0.1, so behind Caddy (another
container) every client had Caddy's address and shared one login-attempt bucket.
"""

from typing import Any

import pytest
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

import simai.__main__ as entry
from simai.core.config import Settings


def _settings(**over: Any) -> Settings:
    return Settings(
        **{"database_url": "postgresql+asyncpg://u:p@h/db", "public_url": "http://x/", **over}
    )


def test_serve_passes_the_trusted_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(entry, "get_settings", lambda: _settings(trusted_proxies="10.0.0.0/8"))
    monkeypatch.setattr(entry.uvicorn, "run", lambda *a, **kw: seen.update(kw))  # pyright: ignore[reportUnknownLambdaType]
    assert entry._serve() == 0  # pyright: ignore[reportPrivateUsage]
    assert seen["proxy_headers"] is True
    assert seen["forwarded_allow_ips"] == "10.0.0.0/8"


def test_default_believes_only_loopback() -> None:
    assert _settings().trusted_proxies == "127.0.0.1"


async def _client_seen(trusted: str, peer: str, forwarded: str | None) -> str:
    seen: dict[str, str] = {}

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        seen["host"] = scope["client"][0]

    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    scope = {"type": "http", "client": (peer, 1234), "headers": headers, "scheme": "http"}
    await ProxyHeadersMiddleware(app, trusted_hosts=trusted)(scope, None, None)  # pyright: ignore[reportArgumentType]
    return seen["host"]


async def test_the_proxy_header_gives_the_real_client() -> None:
    # Compose: "*" (only Caddy and the worker can reach the API; Caddy overwrites the header).
    assert await _client_seen("*", "192.168.32.4", "203.0.113.7") == "203.0.113.7"
    # A peer that is not trusted cannot pick its own address.
    assert await _client_seen("127.0.0.1", "192.168.32.4", "203.0.113.7") == "192.168.32.4"
    assert await _client_seen("127.0.0.1", "127.0.0.1", "203.0.113.7") == "203.0.113.7"
