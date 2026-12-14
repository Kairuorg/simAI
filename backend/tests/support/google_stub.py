"""Fake Google OAuth + Calendar for tests. Test-only: never used by the application.

One implementation serves two harnesses:
- integration tests: ``FakeGoogle.transport()`` is an ``httpx2.MockTransport``;
- browser E2E (scripts/e2e.sh): ``python google_stub.py <port>`` runs it over HTTP and
  its authorize endpoint "consents" at once by redirecting back with a code.

It enforces what matters for SimAI's client: client credentials, single-use codes
bound to the PKCE challenge and redirect URI, refresh tokens that can expire or be
revoked (``invalid_grant``), bearer tokens on the APIs, and the ``fields`` filter.
All events are synthetic.
"""

import base64
import hashlib
import json
import secrets
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

import httpx2
from pydantic import SecretStr

CLIENT_ID = "fake-client.apps.googleusercontent.com"
CLIENT_SECRET = "fake-client-secret"
EMAIL = "owner@example.com"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
ALL_SCOPES = ("openid", "https://www.googleapis.com/auth/userinfo.email", CALENDAR_SCOPE)

Reply = tuple[int, dict[str, str], bytes]


def _json(status: int, body: Any) -> Reply:
    return status, {"Content-Type": "application/json"}, json.dumps(body).encode()


def event(
    event_id: str, title: str, start: datetime, minutes: int = 30, **extra: Any
) -> dict[str, Any]:
    """A Google Calendar API event resource (timed)."""
    end = start + timedelta(minutes=minutes)
    return {
        "id": event_id,
        "status": "confirmed",
        "summary": title,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
        # Fields SimAI must never request (filtered out by ``fields``).
        "description": "Secret agenda: do not leak",
        "attendees": [{"email": "colleague@example.com"}],
        **extra,
    }


def all_day(event_id: str, title: str, day: str) -> dict[str, Any]:
    return {
        "id": event_id,
        "status": "confirmed",
        "summary": title,
        "start": {"date": day},
        "end": {"date": day},
    }


class FakeGoogle:
    def __init__(self, *events: dict[str, Any], base: str = "https://google.test") -> None:
        self.base = base.rstrip("/")
        self.events = list(events)
        self.granted_scopes: tuple[str, ...] = ALL_SCOPES
        self.access_ttl = 3600
        self.issue_refresh_token = True
        self.codes: dict[str, dict[str, str]] = {}
        self.refresh_tokens: set[str] = set()
        self.access_tokens: dict[str, datetime] = {}
        self.revoked: list[str] = []
        self.token_requests: list[str] = []  # grant types
        self.api_requests: list[dict[str, list[str]]] = []
        # (status, reason) answers for the next calendar calls, in order
        self.fail_calendar: list[tuple[int, str]] = []
        self._lock = threading.Lock()

    # ----- settings for SimAI ----------------------------------------------------------

    def settings(self, *, browser_base: str | None = None) -> dict[str, Any]:
        return {
            "google_client_id": CLIENT_ID,
            "google_client_secret": SecretStr(CLIENT_SECRET),
            "google_auth_url": f"{browser_base or self.base}/o/oauth2/v2/auth",
            "google_token_url": f"{self.base}/token",
            "google_revoke_url": f"{self.base}/revoke",
            "google_userinfo_url": f"{self.base}/v1/userinfo",
            "google_calendar_url": f"{self.base}/calendar/v3",
        }

    # ----- test controls ---------------------------------------------------------------

    def expire_grant(self) -> None:
        """Every refresh token stops working (the 7-day "Testing" limit, or a revoke)."""
        with self._lock:
            self.refresh_tokens.clear()
            self.access_tokens.clear()

    def expire_access(self) -> None:
        with self._lock:
            self.access_tokens.clear()

    def authorize(self, url: str) -> tuple[str, dict[str, str]]:
        """Simulate the consent screen: returns (redirect_uri, callback query)."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        status, headers, _ = self._authorize(query)
        if status != 302:
            raise AssertionError(f"authorize refused: {status}")
        location = urlsplit(headers["Location"])
        target = f"{location.scheme}://{location.netloc}{location.path}"
        return target, {k: v[0] for k, v in parse_qs(location.query).items()}

    # ----- protocol ------------------------------------------------------------------------

    def _authorize(self, q: dict[str, str]) -> Reply:
        if q.get("client_id") != CLIENT_ID or q.get("response_type") != "code":
            return _json(400, {"error": "invalid_request"})
        if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            return _json(400, {"error": "invalid_request", "detail": "PKCE required"})
        code = secrets.token_urlsafe(16)
        with self._lock:
            self.codes[code] = {
                "challenge": q["code_challenge"],
                "redirect_uri": q.get("redirect_uri", ""),
            }
        back = urlencode({"code": code, "state": q.get("state", "")})
        return 302, {"Location": f"{q.get('redirect_uri')}?{back}"}, b""

    def _issue(self, *, refresh: bool) -> dict[str, Any]:
        access = "ya29." + secrets.token_urlsafe(24)
        body: dict[str, Any] = {
            "access_token": access,
            "expires_in": self.access_ttl,
            "token_type": "Bearer",
            "scope": " ".join(self.granted_scopes),
        }
        self.access_tokens[access] = datetime.now(UTC) + timedelta(seconds=self.access_ttl)
        if refresh and self.issue_refresh_token:
            token = "1//" + secrets.token_urlsafe(32)
            self.refresh_tokens.add(token)
            body["refresh_token"] = token
        return body

    def _token(self, form: dict[str, str]) -> Reply:
        if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
            return _json(401, {"error": "invalid_client"})
        grant = form.get("grant_type", "")
        with self._lock:
            self.token_requests.append(grant)
            if grant == "authorization_code":
                pending = self.codes.pop(form.get("code", ""), None)
                verifier = form.get("code_verifier", "")
                digest = hashlib.sha256(verifier.encode()).digest()
                challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
                if (
                    pending is None
                    or pending["challenge"] != challenge
                    or pending["redirect_uri"] != form.get("redirect_uri")
                ):
                    return _json(400, {"error": "invalid_grant"})
                return _json(200, self._issue(refresh=True))
            if grant == "refresh_token":
                if form.get("refresh_token") not in self.refresh_tokens:
                    return _json(400, {"error": "invalid_grant"})
                return _json(200, self._issue(refresh=False))
        return _json(400, {"error": "unsupported_grant_type"})

    def _bearer(self, headers: dict[str, str]) -> bool:
        token = headers.get("authorization", "").removeprefix("Bearer ")
        with self._lock:
            expiry = self.access_tokens.get(token)
        return expiry is not None and expiry > datetime.now(UTC)

    def _events(self, q: dict[str, list[str]], headers: dict[str, str]) -> Reply:
        self.api_requests.append(q)
        with self._lock:
            forced = self.fail_calendar.pop(0) if self.fail_calendar else None
        if forced is not None:
            code, reason = forced
            return _json(code, {"error": {"code": code, "errors": [{"reason": reason}]}})
        if not self._bearer(headers):
            return _json(401, {"error": {"code": 401}})
        if CALENDAR_SCOPE not in self.granted_scopes:
            return _json(403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}})
        lo = datetime.fromisoformat(q["timeMin"][0])
        hi = datetime.fromisoformat(q["timeMax"][0])

        def start_of(item: dict[str, Any]) -> datetime:
            start = item["start"]
            if "dateTime" in start:
                return datetime.fromisoformat(start["dateTime"])
            return datetime.fromisoformat(start["date"]).replace(tzinfo=lo.tzinfo)

        items = [e for e in self.events if lo <= start_of(e) < hi]
        items.sort(key=start_of)
        if "fields" in q:  # partial response: only what SimAI asked for
            keep = {"id", "status", "summary", "location", "start", "end"}
            items = [{k: v for k, v in e.items() if k in keep} for e in items]
        return _json(200, {"items": items[: int(q.get("maxResults", ["250"])[0])]})

    def respond(self, method: str, url: str, headers: dict[str, str], body: bytes) -> Reply:
        parts = urlsplit(url)
        path, query = parts.path, parse_qs(parts.query)
        headers = {k.lower(): v for k, v in headers.items()}
        form = {k: v[0] for k, v in parse_qs(body.decode()).items()} if body else {}
        if method == "GET" and path == "/o/oauth2/v2/auth":
            return self._authorize({k: v[0] for k, v in query.items()})
        if method == "POST" and path == "/token":
            return self._token(form)
        if method == "POST" and path == "/revoke":
            token = form.get("token", "")
            with self._lock:
                self.revoked.append(token)
                self.refresh_tokens.discard(token)
                self.access_tokens.pop(token, None)
            return _json(200, {})
        if method == "GET" and path == "/v1/userinfo":
            if not self._bearer(headers):
                return _json(401, {"error": "invalid_token"})
            return _json(200, {"email": EMAIL, "email_verified": True})
        if method == "GET" and path == "/calendar/v3/calendars/primary/events":
            return self._events(query, headers)
        return _json(404, {"error": "not_found"})

    # ----- harnesses -------------------------------------------------------------------

    def transport(self) -> httpx2.MockTransport:
        def handler(request: httpx2.Request) -> httpx2.Response:
            status, headers, content = self.respond(
                request.method, str(request.url), dict(request.headers), request.content
            )
            return httpx2.Response(status, headers=headers, content=content)

        return httpx2.MockTransport(handler)

    def serve(self, host: str, port: int) -> ThreadingHTTPServer:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                status, headers, content = fake.respond(
                    method, self.path, dict(self.headers.items()), body
                )
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self) -> None:
                self._reply("GET")

            def do_POST(self) -> None:
                self._reply("POST")

            def log_message(self, format: str, *args: Any) -> None:
                return

        return ThreadingHTTPServer((host, port), Handler)


def demo_events(timezone: str = "Europe/Istanbul") -> list[dict[str, Any]]:
    """Two synthetic events today (E2E)."""
    zone = ZoneInfo(timezone)
    today = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return [
        event("e2e-1", "Ekip toplantısı", today.replace(hour=9), 30),
        event("e2e-2", "Müşteri görüşmesi", today.replace(hour=14), 60, location="Ofis"),
    ]


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18435
    import os

    host = os.environ.get("SIMAI_E2E_STUB_HOST", "127.0.0.1")
    FakeGoogle(*demo_events()).serve(host, port).serve_forever()
