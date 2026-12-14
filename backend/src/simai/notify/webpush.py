"""Web Push message encryption (RFC 8291, aes128gcm) and VAPID (RFC 8292).

Pure functions on top of ``cryptography``; no network and no database. Kept small on
purpose instead of adding pywebpush (which pulls requests, http-ece and py-vapid).
"""

import base64
import hashlib
import hmac
import json
import os
import struct
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

RECORD_SIZE = 4096
# One record: payload + delimiter + 16-byte tag + 86-byte header must fit in 4096.
MAX_PAYLOAD = RECORD_SIZE - 86 - 16 - 1
VAPID_TTL_SECONDS = 12 * 3600  # RFC 8292: at most 24 hours
_CURVE = ec.SECP256R1()


class WebPushError(ValueError):
    pass


def b64url_decode(value: str) -> bytes:
    value = value.strip()
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _public_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def load_public_key(value: str) -> ec.EllipticCurvePublicKey:
    """A browser's ``p256dh`` key: base64url, uncompressed P-256 point (65 bytes)."""
    try:
        raw = b64url_decode(value)
    except ValueError as exc:
        raise WebPushError("p256dh is not base64url") from exc
    if len(raw) != 65 or raw[0] != 0x04:
        raise WebPushError("p256dh must be an uncompressed P-256 point")
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, raw)
    except ValueError as exc:
        raise WebPushError("p256dh is not a point on P-256") from exc


def load_auth_secret(value: str) -> bytes:
    try:
        raw = b64url_decode(value)
    except ValueError as exc:
        raise WebPushError("auth is not base64url") from exc
    if len(raw) != 16:
        raise WebPushError("auth must be 16 bytes")
    return raw


def private_key_from_raw(value: str) -> ec.EllipticCurvePrivateKey:
    raw = b64url_decode(value)
    if len(raw) != 32:
        raise WebPushError("private key must be 32 bytes")
    return ec.derive_private_key(int.from_bytes(raw, "big"), _CURVE)


def private_key_to_raw(key: ec.EllipticCurvePrivateKey) -> str:
    return b64url_encode(key.private_numbers().private_value.to_bytes(32, "big"))


def public_key_of(key: ec.EllipticCurvePrivateKey) -> str:
    return b64url_encode(_public_bytes(key.public_key()))


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(
    payload: bytes,
    p256dh: str,
    auth: str,
    *,
    sender_key: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    """Encrypt one push message (single aes128gcm record, RFC 8291 section 3-4).

    ``sender_key`` and ``salt`` are fresh random values in production; they can be
    fixed only to check the RFC test vector.
    """
    if len(payload) > MAX_PAYLOAD:
        raise WebPushError("payload too large")
    ua_public = load_public_key(p256dh)
    auth_secret = load_auth_secret(auth)
    sender_key = sender_key or ec.generate_private_key(_CURVE)
    salt = salt if salt is not None else os.urandom(16)
    if len(salt) != 16:
        raise WebPushError("salt must be 16 bytes")

    ua_bytes = _public_bytes(ua_public)
    as_bytes = _public_bytes(sender_key.public_key())
    ecdh_secret = sender_key.exchange(ec.ECDH(), ua_public)
    # HKDF(auth_secret, ecdh_secret, "WebPush: info" || 0x00 || ua_public || as_public, 32)
    prk_key = _hmac(auth_secret, ecdh_secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_bytes + as_bytes + b"\x01")
    # HKDF(salt, IKM, ...) for the content encryption key and nonce
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]

    record = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + struct.pack("!IB", RECORD_SIZE, len(as_bytes)) + as_bytes
    return header + record


def audience(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    return f"{parts.scheme}://{parts.netloc}"


def vapid_authorization(
    endpoint: str,
    private_key: ec.EllipticCurvePrivateKey,
    subject: str,
    *,
    now: float | None = None,
) -> str:
    """``Authorization: vapid t=<JWT>, k=<public key>`` (RFC 8292 section 3)."""
    issued = int(now if now is not None else time.time())
    header = b64url_encode(
        json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode()
    )
    claims = {"aud": audience(endpoint), "exp": issued + VAPID_TTL_SECONDS, "sub": subject}
    body = b64url_encode(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{body}".encode()
    der = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    signature = b64url_encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={header}.{body}.{signature}, k={public_key_of(private_key)}"


@dataclass(frozen=True, slots=True)
class VapidKeys:
    private_raw: str  # base64url 32-byte scalar; stored only in the vault
    public: str  # base64url uncompressed point; given to browsers


def generate_vapid() -> VapidKeys:
    key = ec.generate_private_key(_CURVE)
    return VapidKeys(private_key_to_raw(key), public_key_of(key))
