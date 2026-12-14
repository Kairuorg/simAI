"""Fake Google OAuth + Calendar + Gmail for tests. Test-only: never used by the application.

One implementation serves two harnesses:
- integration tests: ``FakeGoogle.transport()`` is an ``httpx2.MockTransport``;
- browser E2E (scripts/e2e.sh): ``python google_stub.py <port>`` runs it over HTTP and
  its authorize endpoint "consents" at once by redirecting back with a code.

It enforces what matters for SimAI's client: client credentials, single-use codes
bound to the PKCE challenge and redirect URI, refresh tokens that can expire or be
revoked (``invalid_grant``), bearer tokens on the APIs, the scopes each token carries
(only those requested *and* allowed by the "user"), and the ``fields`` filter.
Gmail is read-only here as in Google: any non-GET request to it is recorded in
``gmail_writes`` (tests assert it stays empty). All events and messages are synthetic.
"""

import base64
import hashlib
import json
import re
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
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
ALL_SCOPES = ("openid", EMAIL_SCOPE, CALENDAR_SCOPE)
REQUESTED = {"email": EMAIL_SCOPE}  # short scope names Google expands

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


def message(
    message_id: str,
    subject: str,
    sent_at: datetime,
    *,
    sender: str = EMAIL,
    to: str = "musteri@example.com",
    body: str = "",
    thread: str | None = None,
    labels: tuple[str, ...] = ("SENT",),
) -> dict[str, Any]:
    """A synthetic Gmail message (owner-sent by default)."""
    return {
        "id": message_id,
        "threadId": thread or message_id,
        "labelIds": list(labels),
        "internalDate": str(int(sent_at.timestamp() * 1000)),
        "from": sender,
        "to": to,
        "subject": subject,
        "body": body,
        "snippet": body[:100],
    }


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _full(body: str, depth: int) -> dict[str, Any]:
    """A Gmail-composed mail with an inline image and a PDF attached:
    mixed > related > alternative > text/plain. Like Google's ``fields`` filter, parts
    nested deeper than the request names are left out."""

    def cut(node: dict[str, Any], level: int) -> dict[str, Any]:
        out = {k: v for k, v in node.items() if k != "parts"}
        if "parts" in node and level < depth:
            out["parts"] = [cut(p, level + 1) for p in node["parts"]]
        return out

    tree: dict[str, Any] = {
        "mimeType": "multipart/mixed",
        "parts": [
            {
                "mimeType": "multipart/related",
                "parts": [
                    {
                        "mimeType": "multipart/alternative",
                        "parts": [
                            {"mimeType": "text/plain", "body": {"data": _b64(body)}},
                            {"mimeType": "text/html", "body": {"data": _b64("<p>html</p>")}},
                        ],
                    },
                    {"mimeType": "image/png", "body": {"attachmentId": "img1"}},
                ],
            },
            {"mimeType": "application/pdf", "body": {"attachmentId": "pdf1"}},
        ],
    }
    return cut(tree, 0)


def all_day(event_id: str, title: str, day: str) -> dict[str, Any]:
    return {
        "id": event_id,
        "status": "confirmed",
        "summary": title,
        "start": {"date": day},
        "end": {"date": day},
    }


class FakeGoogle:
    def __init__(
        self,
        *events: dict[str, Any],
        messages: list[dict[str, Any]] | None = None,
        base: str = "https://google.test",
    ) -> None:
        self.base = base.rstrip("/")
        self.events = list(events)
        self.messages = list(messages or [])
        # What the "user" allows on the consent screen; tokens carry the requested subset.
        self.granted_scopes: tuple[str, ...] = (*ALL_SCOPES, GMAIL_SCOPE)
        self.access_ttl = 3600
        self.issue_refresh_token = True
        self.codes: dict[str, dict[str, str]] = {}
        self.refresh_tokens: set[str] = set()
        self.access_tokens: dict[str, datetime] = {}
        self.token_scopes: dict[str, tuple[str, ...]] = {}  # access/refresh token → scopes
        self.gmail_requests: list[tuple[str, dict[str, list[str]]]] = []
        self.gmail_writes: list[str] = []
        self.fail_gmail: list[tuple[int, str]] = []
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
            "google_gmail_url": f"{self.base}/gmail/v1",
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
        requested = {REQUESTED.get(s, s) for s in q.get("scope", "").split()}
        scopes = tuple(s for s in self.granted_scopes if s in requested)
        with self._lock:
            self.codes[code] = {
                "challenge": q["code_challenge"],
                "redirect_uri": q.get("redirect_uri", ""),
                "scopes": " ".join(scopes),
            }
        back = urlencode({"code": code, "state": q.get("state", "")})
        return 302, {"Location": f"{q.get('redirect_uri')}?{back}"}, b""

    def _issue(self, scopes: tuple[str, ...], *, refresh: bool) -> dict[str, Any]:
        access = "ya29." + secrets.token_urlsafe(24)
        body: dict[str, Any] = {
            "access_token": access,
            "expires_in": self.access_ttl,
            "token_type": "Bearer",
            "scope": " ".join(scopes),
        }
        self.access_tokens[access] = datetime.now(UTC) + timedelta(seconds=self.access_ttl)
        self.token_scopes[access] = scopes
        if refresh and self.issue_refresh_token:
            token = "1//" + secrets.token_urlsafe(32)
            self.refresh_tokens.add(token)
            self.token_scopes[token] = scopes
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
                scopes = tuple(pending["scopes"].split())
                return _json(200, self._issue(scopes, refresh=True))
            if grant == "refresh_token":
                token = form.get("refresh_token", "")
                if token not in self.refresh_tokens:
                    return _json(400, {"error": "invalid_grant"})
                return _json(200, self._issue(self.token_scopes.get(token, ()), refresh=False))
        return _json(400, {"error": "unsupported_grant_type"})

    def _bearer(self, headers: dict[str, str]) -> bool:
        token = headers.get("authorization", "").removeprefix("Bearer ")
        with self._lock:
            expiry = self.access_tokens.get(token)
        return expiry is not None and expiry > datetime.now(UTC)

    def _has_scope(self, headers: dict[str, str], scope: str) -> bool:
        token = headers.get("authorization", "").removeprefix("Bearer ")
        with self._lock:
            return scope in self.token_scopes.get(token, ()) and scope in self.granted_scopes

    # ----- Gmail ---------------------------------------------------------------------

    def _matches(self, item: dict[str, Any], query: str) -> bool:
        now = datetime.now(UTC)
        if "in:sent" in query and "SENT" not in item["labelIds"]:
            return False
        newer = re.search(r"newer_than:(\d+)d", query)
        if newer:
            sent = datetime.fromtimestamp(int(item["internalDate"]) / 1000, tz=UTC)
            if sent < now - timedelta(days=int(newer.group(1))):
                return False
        group = re.search(r"\((.*)\)", query)
        if group:
            for term in group.group(1).split(" OR "):
                subject = re.fullmatch(r'subject:"(.+)"', term)
                label = re.fullmatch(r"label:(\S+)", term)
                if subject and subject.group(1).lower() in item["subject"].lower():
                    return True
                if label and label.group(1).lower() in [x.lower() for x in item["labelIds"]]:
                    return True
            return False
        free = re.sub(r"\S+:\S+", "", query).strip().lower()
        text = f"{item['subject']} {item['body']} {item['from']}".lower()
        return not free or free in text

    def _meta(self, item: dict[str, Any], wanted: list[str], *, snippet: bool) -> dict[str, Any]:
        headers = {"From": item["from"], "To": item["to"], "Subject": item["subject"]}
        out: dict[str, Any] = {
            "id": item["id"],
            "threadId": item["threadId"],
            "labelIds": item["labelIds"],
            "internalDate": item["internalDate"],
            "payload": {
                "headers": [{"name": k, "value": v} for k, v in headers.items() if k in wanted]
            },
        }
        if snippet:
            out["snippet"] = item["snippet"]
        return out

    def _gmail(
        self, method: str, path: str, q: dict[str, list[str]], headers: dict[str, str]
    ) -> Reply:
        self.gmail_requests.append((path, q))
        if method != "GET":
            self.gmail_writes.append(f"{method} {path}")
            return _json(405, {"error": {"code": 405}})
        with self._lock:
            forced = self.fail_gmail.pop(0) if self.fail_gmail else None
        if forced is not None:
            code, reason = forced
            return _json(code, {"error": {"code": code, "errors": [{"reason": reason}]}})
        if not self._bearer(headers):
            return _json(401, {"error": {"code": 401}})
        if not self._has_scope(headers, GMAIL_SCOPE):
            return _json(403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}})
        rest = path.removeprefix("/gmail/v1/users/me/")
        wanted = q.get("metadataHeaders", [])
        by_id = {m["id"]: m for m in self.messages}
        if rest == "messages":
            query = q.get("q", [""])[0]
            found = sorted(
                (m for m in self.messages if self._matches(m, query)),
                key=lambda m: -int(m["internalDate"]),
            )
            limit = int(q.get("maxResults", ["100"])[0])
            return _json(
                200,
                {"messages": [{"id": m["id"], "threadId": m["threadId"]} for m in found[:limit]]},
            )
        if rest.startswith("messages/"):
            item = by_id.get(rest.removeprefix("messages/"))
            if item is None:
                return _json(404, {"error": {"code": 404}})
            if q.get("format", [""])[0] == "full":
                fields = q.get("fields", [""])[0]
                depth = fields.count("parts(") if fields else 99
                return _json(200, {"id": item["id"], "payload": _full(item["body"], depth)})
            return _json(200, self._meta(item, wanted, snippet=True))
        if rest.startswith("threads/"):
            thread_id = rest.removeprefix("threads/")
            items = [m for m in self.messages if m["threadId"] == thread_id]
            if not items:
                return _json(404, {"error": {"code": 404}})
            items.sort(key=lambda m: int(m["internalDate"]))
            return _json(
                200,
                {
                    "id": thread_id,
                    "messages": [self._meta(m, wanted, snippet=False) for m in items],
                },
            )
        return _json(404, {"error": {"code": 404}})

    def _events(self, q: dict[str, list[str]], headers: dict[str, str]) -> Reply:
        self.api_requests.append(q)
        with self._lock:
            forced = self.fail_calendar.pop(0) if self.fail_calendar else None
        if forced is not None:
            code, reason = forced
            return _json(code, {"error": {"code": code, "errors": [{"reason": reason}]}})
        if not self._bearer(headers):
            return _json(401, {"error": {"code": 401}})
        if not self._has_scope(headers, CALENDAR_SCOPE):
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
        if path.startswith("/gmail/v1/"):
            return self._gmail(method, path, query, headers)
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

            def do_PUT(self) -> None:
                self._reply("PUT")

            def do_DELETE(self) -> None:
                self._reply("DELETE")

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


def demo_messages() -> list[dict[str, Any]]:
    """One unanswered synthetic quote sent five days ago, and one answered (E2E)."""
    now = datetime.now(UTC)
    return [
        message(
            "e2e-q1",
            "Web sitesi teklif",
            now - timedelta(days=5),
            to="Örnek Müşteri <musteri@example.com>",
            body="Merhaba,\nWeb sitesi için teklifimiz toplam 12.500 TL'dir.\nSaygılarımla",
        ),
        message("e2e-q2", "Logo teklif", now - timedelta(days=6), to="baska@example.com"),
        message(
            "e2e-q2r",
            "Re: Logo teklif",
            now - timedelta(days=5),
            sender="baska@example.com",
            to=EMAIL,
            thread="e2e-q2",
            labels=("INBOX",),
        ),
    ]


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18435
    import os

    host = os.environ.get("SIMAI_E2E_STUB_HOST", "127.0.0.1")
    FakeGoogle(*demo_events(), messages=demo_messages()).serve(host, port).serve_forever()
