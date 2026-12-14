"""Fake Web Push service (a stand-in for FCM / Mozilla / Apple). Test-only.

It plays both roles a real browser + push service would:
- ``new_subscription()`` creates a subscription with a real P-256 key pair and auth
  secret, as ``PushManager.subscribe`` does in a browser;
- ``POST /push/<token>`` checks what a real push service checks (VAPID JWT signed by
  the advertised key, audience, expiry, ``Content-Encoding: aes128gcm``, ``TTL``) and
  then **decrypts** the message with the subscription's private key. A test that reads
  ``received`` therefore proves the encryption is correct end to end.

Two harnesses use it: integration tests via ``transport()`` (``httpx2.MockTransport``)
and browser E2E via ``python push_stub.py <port>`` (scripts/e2e.sh).
"""

import base64
import hashlib
import hmac
import json
import secrets
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import httpx2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_CURVE = ec.SECP256R1()


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64e(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def decrypt(body: bytes, ua_private: ec.EllipticCurvePrivateKey, auth_secret: bytes) -> bytes:
    """RFC 8291 decryption of a single-record aes128gcm message."""
    salt, (_, id_len) = body[:16], struct.unpack("!IB", body[16:21])
    as_bytes = body[21 : 21 + id_len]
    ciphertext = body[21 + id_len :]
    as_public = ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, as_bytes)
    ecdh_secret = ua_private.exchange(ec.ECDH(), as_public)
    prk_key = _hmac(auth_secret, ecdh_secret)
    ua_bytes = _point(ua_private.public_key())
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_bytes + as_bytes + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    plain = AESGCM(cek).decrypt(nonce, ciphertext, None)
    end = plain.rstrip(b"\x00")
    if not end.endswith(b"\x02"):
        raise ValueError("missing last-record delimiter")
    return end[:-1]


def verify_vapid(authorization: str, endpoint: str) -> dict[str, Any]:
    """Check ``vapid t=..., k=...`` like a push service. Returns the JWT claims."""
    if not authorization.startswith("vapid "):
        raise ValueError("not a vapid authorization")
    params = dict(p.strip().split("=", 1) for p in authorization[6:].split(","))
    header, body, signature = params["t"].split(".")
    key = ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, _b64d(params["k"]))
    raw = _b64d(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    try:
        key.verify(der, f"{header}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise ValueError("bad vapid signature") from exc
    if json.loads(_b64d(header)) != {"typ": "JWT", "alg": "ES256"}:
        raise ValueError("bad jwt header")
    claims = json.loads(_b64d(body))
    parts = urlsplit(endpoint)
    if claims.get("aud") != f"{parts.scheme}://{parts.netloc}":
        raise ValueError("bad audience")
    if not 0 < claims["exp"] - time.time() <= 24 * 3600:
        raise ValueError("bad expiry")
    if not str(claims.get("sub", "")).startswith(("mailto:", "https://", "http://")):
        raise ValueError("bad subject")
    claims["k"] = params["k"]
    return claims


@dataclass
class _Sub:
    private: ec.EllipticCurvePrivateKey
    auth: bytes
    status: int = 201  # what the "push service" answers (e.g. 410 = unsubscribed)


@dataclass
class FakePush:
    base_url: str = "https://push.example.test"
    subs: dict[str, _Sub] = field(default_factory=dict[str, _Sub])
    received: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    rejected: list[str] = field(default_factory=list[str])
    lock: threading.Lock = field(default_factory=threading.Lock)

    def new_subscription(self) -> dict[str, Any]:
        token = secrets.token_urlsafe(16)
        private = ec.generate_private_key(_CURVE)
        auth = secrets.token_bytes(16)
        with self.lock:
            self.subs[token] = _Sub(private, auth)
        return {
            "endpoint": f"{self.base_url}/push/{token}",
            "keys": {"p256dh": _b64e(_point(private.public_key())), "auth": _b64e(auth)},
        }

    def set_status(self, endpoint: str, status: int) -> None:
        self.subs[endpoint.rsplit("/", 1)[1]].status = status

    def handle(self, path: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        token = path.rsplit("/", 1)[1]
        endpoint = f"{self.base_url}/push/{token}"
        with self.lock:
            sub = self.subs.get(token)
        if sub is None:
            return 404, b""
        if sub.status >= 400:
            return sub.status, b""
        try:
            if headers.get("content-encoding") != "aes128gcm":
                raise ValueError("content-encoding")
            if not headers.get("ttl", "").isdigit():
                raise ValueError("ttl")
            claims = verify_vapid(headers.get("authorization", ""), endpoint)
            payload = json.loads(decrypt(body, sub.private, sub.auth))
        except (ValueError, KeyError) as exc:
            with self.lock:
                self.rejected.append(str(exc))
            return 400, b""
        with self.lock:
            self.received.append(
                {
                    "endpoint": endpoint,
                    "payload": payload,
                    "urgency": headers.get("urgency"),
                    "ttl": int(headers["ttl"]),
                    "sub": claims["sub"],
                    "k": claims["k"],
                    "size": len(body),
                }
            )
        return sub.status, b""

    def transport(self) -> httpx2.MockTransport:
        def handler(request: httpx2.Request) -> httpx2.Response:
            headers = {k.lower(): v for k, v in request.headers.items()}
            status, content = self.handle(request.url.path, headers, request.content)
            return httpx2.Response(status, content=content)

        return httpx2.MockTransport(handler)

    def serve(self, host: str, port: int) -> ThreadingHTTPServer:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, status: int, data: object) -> None:
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path == "/push/new":
                    self._json(200, fake.new_subscription())
                elif self.path == "/push/received":
                    with fake.lock:
                        self._json(200, {"received": fake.received, "rejected": fake.rejected})
                else:
                    self._json(404, {})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                headers = {k.lower(): v for k, v in self.headers.items()}
                status, _ = fake.handle(self.path, headers, body)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    # E2E: the browser never talks to this server; the test (Node side) fetches a
    # subscription from /push/new and SimAI's worker posts messages to /push/<token>.
    port = int(sys.argv[1])
    base = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{port}"
    FakePush(base_url=base).serve("0.0.0.0", port).serve_forever()  # noqa: S104 - test stub
