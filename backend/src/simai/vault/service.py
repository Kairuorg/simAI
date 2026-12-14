"""Store, reveal, delete and re-encrypt secrets."""

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.ids import uuid7
from simai.vault.keyring import Keyring, Sealed
from simai.vault.models import Secret


class SecretNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class SecretInfo:
    """Metadata safe to display; never contains the secret value."""

    id: uuid.UUID
    kind: str
    label: str
    key_version: int


def _aad(secret_id: uuid.UUID, owner_id: uuid.UUID, kind: str) -> bytes:
    # Binds ciphertext to its row: swapping ciphertexts between rows fails to decrypt.
    return f"simai-secret:v1:{secret_id}:{owner_id}:{kind}".encode()


class VaultService:
    def __init__(self, keyring: Keyring) -> None:
        self._keyring = keyring

    async def store(
        self, db: AsyncSession, *, owner_id: uuid.UUID, kind: str, label: str, value: str
    ) -> SecretInfo:
        secret_id = uuid7()
        sealed = self._keyring.seal(value.encode(), _aad(secret_id, owner_id, kind))
        row = Secret(
            id=secret_id,
            owner_id=owner_id,
            kind=kind,
            label=label,
            key_version=sealed.key_version,
            nonce=sealed.nonce,
            ciphertext=sealed.ciphertext,
        )
        db.add(row)
        await db.flush()
        return SecretInfo(row.id, row.kind, row.label, row.key_version)

    async def _get(self, db: AsyncSession, secret_id: uuid.UUID, owner_id: uuid.UUID) -> Secret:
        row = (
            await db.execute(
                select(Secret).where(Secret.id == secret_id, Secret.owner_id == owner_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise SecretNotFoundError(str(secret_id))
        return row

    async def reveal(self, db: AsyncSession, secret_id: uuid.UUID, owner_id: uuid.UUID) -> str:
        row = await self._get(db, secret_id, owner_id)
        sealed = Sealed(row.key_version, row.nonce, row.ciphertext)
        return self._keyring.open(sealed, _aad(row.id, row.owner_id, row.kind)).decode()

    async def replace(
        self, db: AsyncSession, secret_id: uuid.UUID, owner_id: uuid.UUID, value: str
    ) -> None:
        """Re-encrypt a new value into the same row (e.g. a refreshed OAuth token)."""
        row = await self._get(db, secret_id, owner_id)
        sealed = self._keyring.seal(value.encode(), _aad(row.id, row.owner_id, row.kind))
        row.key_version, row.nonce, row.ciphertext = (
            sealed.key_version,
            sealed.nonce,
            sealed.ciphertext,
        )
        await db.flush()

    async def delete(self, db: AsyncSession, secret_id: uuid.UUID, owner_id: uuid.UUID) -> None:
        deleted = (
            await db.execute(
                delete(Secret)
                .where(Secret.id == secret_id, Secret.owner_id == owner_id)
                .returning(Secret.id)
            )
        ).scalar_one_or_none()
        if deleted is None:
            raise SecretNotFoundError(str(secret_id))

    async def rotate_all(self, db: AsyncSession) -> int:
        """Re-encrypt every secret not yet on the current key version."""
        rows = (
            await db.execute(
                select(Secret).where(Secret.key_version != self._keyring.current_version)
            )
        ).scalars()
        count = 0
        for row in rows:
            aad = _aad(row.id, row.owner_id, row.kind)
            plain = self._keyring.open(Sealed(row.key_version, row.nonce, row.ciphertext), aad)
            sealed = self._keyring.seal(plain, aad)
            row.key_version, row.nonce, row.ciphertext = (
                sealed.key_version,
                sealed.nonce,
                sealed.ciphertext,
            )
            row.rotated_at = utcnow()
            count += 1
        await db.flush()
        return count
