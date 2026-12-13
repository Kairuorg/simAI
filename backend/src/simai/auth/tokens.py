"""Opaque random tokens; only their SHA-256 digests are stored."""

import hashlib
import hmac
import secrets


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_setup_code() -> str:
    """Human-typable one-time setup code, e.g. 'K7QX-M2PA-9DTR-WB4H'."""
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L
    raw = "".join(secrets.choice(alphabet) for _ in range(16))
    return "-".join(raw[i : i + 4] for i in range(0, 16, 4))


def normalize_setup_code(code: str) -> str:
    return code.strip().upper().replace(" ", "")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def digests_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
