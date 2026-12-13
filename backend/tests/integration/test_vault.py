import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth.models import User
from simai.vault.keyring import DecryptionError, Keyring, generate_key_line
from simai.vault.models import Secret
from simai.vault.service import SecretNotFoundError, VaultService

pytestmark = pytest.mark.integration


async def _owner(db: AsyncSession, email: str = "o@example.com") -> uuid.UUID:
    user = User(email=email, password_hash="x")
    db.add(user)
    await db.flush()
    return user.id


def _keyring(path: Path) -> Keyring:
    os.chmod(path, 0o600)
    return Keyring.from_file(path)


async def test_store_and_reveal(db: AsyncSession, master_key_file: Path) -> None:
    vault = VaultService(_keyring(master_key_file))
    owner = await _owner(db)
    info = await vault.store(
        db, owner_id=owner, kind="llm_api_key", label="test", value="sk-test-123"
    )
    await db.commit()
    row = (await db.execute(select(Secret))).scalar_one()
    assert b"sk-test-123" not in row.ciphertext
    assert await vault.reveal(db, info.id, owner) == "sk-test-123"


async def test_owner_isolation(db: AsyncSession, master_key_file: Path) -> None:
    vault = VaultService(_keyring(master_key_file))
    owner = await _owner(db)
    other = await _owner(db, "other@example.com")
    info = await vault.store(db, owner_id=owner, kind="k", label="l", value="v")
    with pytest.raises(SecretNotFoundError):
        await vault.reveal(db, info.id, other)
    with pytest.raises(SecretNotFoundError):
        await vault.delete(db, info.id, other)


async def test_tampered_metadata_fails_decryption(db: AsyncSession, master_key_file: Path) -> None:
    vault = VaultService(_keyring(master_key_file))
    owner = await _owner(db)
    info = await vault.store(db, owner_id=owner, kind="gmail_token", label="l", value="v")
    await db.execute(update(Secret).values(kind="other_kind"))
    with pytest.raises(DecryptionError):
        await vault.reveal(db, info.id, owner)


async def test_delete(db: AsyncSession, master_key_file: Path) -> None:
    vault = VaultService(_keyring(master_key_file))
    owner = await _owner(db)
    info = await vault.store(db, owner_id=owner, kind="k", label="l", value="v")
    await vault.delete(db, info.id, owner)
    with pytest.raises(SecretNotFoundError):
        await vault.reveal(db, info.id, owner)


async def test_rotate_all(db: AsyncSession, tmp_path: Path, master_key_file: Path) -> None:
    v1 = VaultService(_keyring(master_key_file))
    owner = await _owner(db)
    info = await v1.store(db, owner_id=owner, kind="k", label="l", value="rotate-me")
    rotated_file = tmp_path / "rotated.key"
    rotated_file.write_text(master_key_file.read_text() + "\n" + generate_key_line(2))
    v2 = VaultService(_keyring(rotated_file))
    assert await v2.rotate_all(db) == 1
    assert (await db.execute(select(Secret.key_version))).scalar_one() == 2
    assert await v2.reveal(db, info.id, owner) == "rotate-me"
    assert await v2.rotate_all(db) == 0
