"""Fake RSS/Atom host for tests (synthetic data only). Test-only.

Two harnesses use it:
- integration/unit tests: ``transport()`` (``httpx2.MockTransport``) plus ``resolve`` as the
  NetGuard resolver, so tests control what every host name resolves to;
- browser E2E: ``python feed_stub.py <port>`` serves the same feeds over HTTP
  (scripts/e2e.sh). ``POST /feed/<name>/add?title=...`` appends an item.

Every request is recorded with the address it was sent to (``ip``) and its ``host``
header, so tests can prove the connection went to the checked address.
"""

import sys
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

import httpx2

PUBLIC_IP = "93.184.215.14"  # a globally routable address (never contacted)


def rss(title: str, items: list[dict[str, Any]]) -> bytes:
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0"><channel>',
        f"<title>{escape(title)}</title><link>https://news.example.test/</link>",
    ]
    for item in items:
        parts.append(
            "<item>"
            f"<guid>{escape(item['guid'])}</guid>"
            f"<title>{escape(item['title'])}</title>"
            f"<link>{escape(item.get('link', 'https://news.example.test/' + item['guid']))}</link>"
            f"<pubDate>{format_datetime(item['published'])}</pubDate>"
            f"<description>{escape(item.get('summary', ''))}</description>"
            "</item>"
        )
    parts.append("</channel></rss>")
    return "".join(parts).encode()


@dataclass
class _Route:
    status: int = 200
    body: bytes = b""
    content_type: str = "application/rss+xml"
    headers: dict[str, str] = field(default_factory=dict[str, str])


@dataclass
class FakeFeeds:
    """Host name → address map and path → response routes."""

    dns: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    routes: dict[tuple[str, str], _Route] = field(default_factory=dict[tuple[str, str], _Route])
    items: dict[str, list[dict[str, Any]]] = field(default_factory=dict[str, list[dict[str, Any]]])
    requests: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    lookups: list[str] = field(default_factory=list[str])
    etag_support: bool = True
    lock: threading.Lock = field(default_factory=threading.Lock)

    def host(self, name: str, *addresses: str) -> None:
        self.dns[name] = list(addresses or (PUBLIC_IP,))

    def route(self, host: str, path: str, **kwargs: Any) -> None:
        self.routes[(host, path)] = _Route(**kwargs)

    def feed(self, host: str, path: str, name: str, count: int = 3) -> str:
        """A synthetic RSS feed with ``count`` recent items; returns its https URL."""
        now = datetime.now(UTC)
        self.items[name] = [
            {
                "guid": f"{name}-{i}",
                "title": f"Örnek haber {i}",
                "summary": f"<p>Sentetik özet <b>{i}</b></p>",
                "published": now - timedelta(hours=i + 1),
            }
            for i in range(count)
        ]
        self.routes[(host, path)] = _Route(body=b"", headers={"x-feed": name})
        if host not in self.dns:
            self.host(host)
        return f"https://{host}{path}"

    def add_item(self, name: str, title: str, summary: str = "", **extra: Any) -> None:
        with self.lock:
            items = self.items[name]
            items.insert(
                0,
                {
                    "guid": f"{name}-{len(items)}",
                    "title": title,
                    "summary": summary,
                    "published": datetime.now(UTC),
                    **extra,
                },
            )

    async def resolve(self, host: str, port: int) -> list[str]:
        self.lookups.append(host)
        if host not in self.dns:
            raise OSError(f"unknown host {host}")
        return self.dns[host]

    def handle(
        self, ip: str, path: str, headers: dict[str, str]
    ) -> tuple[int, dict[str, str], bytes]:
        host = headers.get("host", "").split(":")[0].strip("[]")
        with self.lock:
            self.requests.append({"ip": ip, "host": host, "path": path, "headers": headers})
            route = self.routes.get((host, path))
            if route is None:
                return 404, {}, b""
            name = route.headers.get("x-feed")
            body = route.body
            out = {"content-type": route.content_type, **route.headers}
            if name is not None:
                body = rss(f"Örnek kaynak {name}", self.items[name])
                etag = f'"{name}-{len(self.items[name])}"'
                if self.etag_support:
                    out["etag"] = etag
                    if headers.get("if-none-match") == etag:
                        return 304, {"etag": etag}, b""
            return route.status, out, body

    def transport(self) -> httpx2.MockTransport:
        def handler(request: httpx2.Request) -> httpx2.Response:
            headers = {k.lower(): v for k, v in request.headers.items()}
            ip = (request.url.host or "").strip("[]")
            status, out, body = self.handle(ip, request.url.path, headers)
            return httpx2.Response(status, headers=out, content=body)

        return httpx2.MockTransport(handler)

    def serve(self, host: str, port: int) -> ThreadingHTTPServer:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, headers: dict[str, str], body: bytes) -> None:
                self.send_response(status)
                for key, value in headers.items():
                    if key != "x-feed":
                        self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                headers = {k.lower(): v for k, v in self.headers.items()}
                self._send(*fake.handle(self.client_address[0], urlsplit(self.path).path, headers))

            def do_POST(self) -> None:
                parts = urlsplit(self.path)
                segments = parts.path.strip("/").split("/")
                if len(segments) == 3 and segments[0] == "feed" and segments[2] == "add":
                    title = parse_qs(parts.query).get("title", ["Yeni haber"])[0]
                    fake.add_item(segments[1], title)
                    self._send(204, {}, b"")
                else:
                    self._send(404, {}, b"")

            def log_message(self, format: str, *args: Any) -> None:
                pass

        return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    # E2E: SimAI fetches http://host.docker.internal:<port>/feed/<name>.xml from the
    # containers; the Host header is whatever the URL said, so both names are served.
    port = int(sys.argv[1])
    stub = FakeFeeds()
    for name in ("haberler",):
        for host in ("host.docker.internal", "localhost", "127.0.0.1"):
            stub.feed(host, f"/feed/{name}.xml", name, count=3)
    stub.serve("0.0.0.0", port).serve_forever()  # noqa: S104 - test stub
