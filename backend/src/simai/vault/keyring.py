"""AES-256-GCM keyring backed by a master key file.

File format: one key per line, ``<version>:<base64 32-byte key>``. The highest
version is used for new encryptions; older versions remain for decryption until
re-encrypted (rotation). Lines starting with '#' are ignored.
"""

import base64
import binascii
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12


class KeyringError(RuntimeError):
    pass


class DecryptionError(KeyringError):
    pass


@dataclass(frozen=True, slots=True)
class Sealed:
    key_version: int
    nonce: bytes
    ciphertext: bytes


class Keyring:
    def __init__(self, keys: dict[int, bytes]) -> None:
        if not keys:
            raise KeyringError("Keyring is empty")
        for version, key in keys.items():
            if version < 1 or len(key) != KEY_BYTES:
                raise KeyringError(f"Invalid key for version {version}")
        self._keys = dict(keys)
        self.current_version = max(keys)

    @classmethod
    def from_file(cls, path: Path) -> "Keyring":
        try:
            mode = path.stat().st_mode
            text = path.read_text()
        except OSError as exc:
            raise KeyringError(f"Cannot read master key file {path}") from exc
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise KeyringError(f"Master key file {path} must not be group/world accessible")
        keys: dict[int, bytes] = {}
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            version_str, _, b64 = line.partition(":")
            try:
                keys[int(version_str)] = base64.b64decode(b64, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise KeyringError("Malformed master key file") from exc
        return cls(keys)

    def seal(self, plaintext: bytes, aad: bytes) -> Sealed:
        nonce = os.urandom(NONCE_BYTES)
        ct = AESGCM(self._keys[self.current_version]).encrypt(nonce, plaintext, aad)
        return Sealed(self.current_version, nonce, ct)

    def open(self, sealed: Sealed, aad: bytes) -> bytes:
        key = self._keys.get(sealed.key_version)
        if key is None:
            raise DecryptionError(f"Unknown key version {sealed.key_version}")
        try:
            return AESGCM(key).decrypt(sealed.nonce, sealed.ciphertext, aad)
        except InvalidTag as exc:
            raise DecryptionError("Ciphertext authentication failed") from exc


def generate_key_line(version: int = 1) -> str:
    return f"{version}:{base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode()}"
