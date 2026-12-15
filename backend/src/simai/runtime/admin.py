"""Operator commands that need the database (``python -m simai reset-mfa``)."""

from simai.audit import service as audit
from simai.auth import service as auth
from simai.core.config import Settings
from simai.core.db import create_engine, create_sessionmaker
from simai.mfa.service import Mfa
from simai.vault.keyring import Keyring
from simai.vault.service import VaultService


async def reset_mfa(settings: Settings, email: str) -> bool:
    """Remove every second factor of an account and sign all its sessions out.

    For an owner who lost both the device and the recovery codes. Whoever can run this
    already controls the server, the same root of trust as the setup code.
    """
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        keyring = Keyring.from_file(settings.master_key_file) if settings.master_key_file else None
        mfa = Mfa(
            VaultService(keyring) if keyring is not None else None,
            settings.public_url,
            settings.public_origin,
        )
        async with create_sessionmaker(engine)() as db:
            user = await auth.find_user(db, email)
            if user is None:
                return False
            await mfa.reset(db, user.id)
            await auth.revoke_all_sessions(db, user.id)
            await audit.record(
                db, action="auth.mfa_reset", actor="operator", owner_id=user.id, details={}
            )
            await db.commit()
            return True
    finally:
        await engine.dispose()
