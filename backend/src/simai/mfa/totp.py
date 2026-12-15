"""RFC 6238 TOTP (SHA-1, 6 digits, 30 s) on top of ``cryptography``; QR codes via segno."""

import base64
import hmac
import secrets
from urllib.parse import quote, urlencode

import segno
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1  # accept one step before and after (clock drift)
ISSUER = "SimAI"


def new_secret() -> bytes:
    return secrets.token_bytes(20)


def to_base32(secret: bytes) -> str:
    return base64.b32encode(secret).decode().rstrip("=")


def _totp(secret: bytes) -> TOTP:
    return TOTP(secret, DIGITS, SHA1(), STEP_SECONDS, enforce_key_length=False)  # noqa: S303 - RFC 6238 default; every authenticator app uses SHA-1


def code_at(secret: bytes, step: int) -> str:
    return _totp(secret).generate(step * STEP_SECONDS).decode()


def matching_step(secret: bytes, code: str, now: float, last_step: int | None) -> int | None:
    """The time step ``code`` belongs to (within the window), if newer than ``last_step``."""
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    current = int(now // STEP_SECONDS)
    found = None
    for step in range(current - WINDOW, current + WINDOW + 1):
        # Check every step (constant work); keep the match.
        if hmac.compare_digest(code_at(secret, step), code) and found is None:
            found = step
    if found is None or (last_step is not None and found <= last_step):
        return None
    return found


def otpauth_uri(secret: bytes, account: str) -> str:
    label = quote(f"{ISSUER}:{account}")
    query = urlencode({"secret": to_base32(secret), "issuer": ISSUER, "digits": DIGITS})
    return f"otpauth://totp/{label}?{query}"


def qr_data_uri(uri: str) -> str:
    """An SVG data URI (allowed by the app's CSP: img-src 'self' data:)."""
    return segno.make(uri, error="m").svg_data_uri(scale=5, border=2)
