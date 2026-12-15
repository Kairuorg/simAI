"""Second factors and short-lived challenges. The API layer records the audit events.

- TOTP: one authenticator app per owner, secret sealed in the vault, ±1 step, a code is
  never accepted twice.
- Recovery codes: 10 single-use codes, SHA-256 digests only; a new set replaces the old.
- Passkeys (WebAuthn): attestation "none", user verification required (so a passkey alone
  is two factors), discoverable credentials, signature counter checked.
- Challenges: single-use tokens with an expiry and an attempt limit, digests only.
"""

import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import exceptions as webauthn_errors
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from simai.auth import tokens
from simai.core.clock import utcnow
from simai.mfa import totp
from simai.mfa.models import Challenge, Passkey, RecoveryCode, SecuritySettings, TotpFactor
from simai.vault.service import VaultService

RECOVERY_CODES = 10
_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
MAX_ATTEMPTS = 5
LOGIN_TTL = timedelta(minutes=5)
WEBAUTHN_TTL = timedelta(minutes=5)
WEBAUTHN_TIMEOUT_MS = 120_000


class MfaError(Exception):
    """Messages are safe to show."""


class MfaUnavailableError(MfaError):
    pass


class PasskeyError(MfaError):
    pass


@dataclass(frozen=True, slots=True)
class PasskeyInfo:
    id: uuid.UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None
    backed_up: bool


@dataclass(frozen=True, slots=True)
class MfaStatus:
    totp: bool
    passkeys: list[PasskeyInfo]
    recovery_codes_left: int
    passkey_for_risky_approvals: bool

    @property
    def enabled(self) -> bool:
        return self.totp or bool(self.passkeys)


@dataclass(frozen=True, slots=True)
class TotpSetup:
    secret: str
    uri: str
    qr: str


@dataclass(frozen=True, slots=True)
class PasskeyResult:
    owner_id: uuid.UUID
    passkey_id: uuid.UUID
    data: dict[str, Any]


def normalize_recovery(code: str) -> str:
    return code.strip().upper().replace("-", "").replace(" ", "")


def _new_recovery_code() -> str:
    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(12))
    return "-".join(raw[i : i + 4] for i in range(0, 12, 4))


def _info(p: Passkey) -> PasskeyInfo:
    return PasskeyInfo(p.id, p.name, p.created_at, p.last_used_at, p.backed_up)


class Mfa:
    def __init__(self, vault: VaultService | None, public_url: str, origin: str) -> None:
        self._vault = vault
        self.rp_id = urlsplit(public_url).hostname or "localhost"
        self.origin = origin

    # ----- status ------------------------------------------------------------------

    async def status(self, db: AsyncSession, owner_id: uuid.UUID) -> MfaStatus:
        factor = await db.get(TotpFactor, owner_id)
        passkeys = (
            await db.execute(
                select(Passkey).where(Passkey.owner_id == owner_id).order_by(Passkey.created_at)
            )
        ).scalars()
        left = (
            await db.execute(
                select(func.count())
                .select_from(RecoveryCode)
                .where(RecoveryCode.owner_id == owner_id, RecoveryCode.used_at.is_(None))
            )
        ).scalar_one()
        settings = await db.get(SecuritySettings, owner_id)
        return MfaStatus(
            totp=factor is not None and factor.confirmed_at is not None,
            passkeys=[_info(p) for p in passkeys],
            recovery_codes_left=left,
            passkey_for_risky_approvals=bool(settings and settings.passkey_for_risky_approvals),
        )

    async def enabled(self, db: AsyncSession, owner_id: uuid.UUID) -> bool:
        return (await self.status(db, owner_id)).enabled

    async def set_passkey_for_risky_approvals(
        self, db: AsyncSession, owner_id: uuid.UUID, on: bool
    ) -> None:
        if on and not (await self.status(db, owner_id)).passkeys:
            raise PasskeyError("Add a passkey first")
        settings = await db.get(SecuritySettings, owner_id)
        if settings is None:
            settings = SecuritySettings(owner_id=owner_id)
            db.add(settings)
        settings.passkey_for_risky_approvals = on
        await db.flush()

    # ----- challenges --------------------------------------------------------------

    async def new_challenge(
        self,
        db: AsyncSession,
        purpose: str,
        *,
        owner_id: uuid.UUID | None,
        ttl: timedelta,
        challenge: bytes | None = None,
        data: dict[str, Any] | None = None,
    ) -> str:
        token = tokens.new_token()
        db.add(
            Challenge(
                id=tokens.digest(token),
                owner_id=owner_id,
                purpose=purpose,
                challenge=challenge,
                data=data or {},
                attempts=0,
                expires_at=utcnow() + ttl,
            )
        )
        await db.flush()
        return token

    async def challenge(self, db: AsyncSession, token: str, purpose: str) -> Challenge | None:
        """A live challenge, counting this attempt (locked; the caller commits)."""
        row = (
            await db.execute(
                select(Challenge).where(Challenge.id == tokens.digest(token)).with_for_update()
            )
        ).scalar_one_or_none()
        if (
            row is None
            or row.purpose != purpose
            or row.used_at is not None
            or row.expires_at <= utcnow()
            or row.attempts >= MAX_ATTEMPTS
        ):
            return None
        row.attempts += 1
        await db.flush()
        return row

    @staticmethod
    def consume(row: Challenge) -> None:
        row.used_at = utcnow()

    # ----- TOTP --------------------------------------------------------------------

    def _need_vault(self) -> VaultService:
        if self._vault is None:
            raise MfaUnavailableError("The server has no master key, so TOTP is unavailable")
        return self._vault

    async def begin_totp(self, db: AsyncSession, owner_id: uuid.UUID, account: str) -> TotpSetup:
        vault = self._need_vault()
        factor = await db.get(TotpFactor, owner_id, with_for_update=True)
        if factor is not None and factor.confirmed_at is not None:
            raise MfaError("An authenticator app is already set up")
        secret = totp.new_secret()
        if factor is not None:  # an unfinished setup: start again with a new secret
            await vault.delete(db, factor.secret_id, owner_id)
            await db.delete(factor)
            await db.flush()
        info = await vault.store(
            db, owner_id=owner_id, kind="totp", label="Authenticator app", value=secret.hex()
        )
        db.add(TotpFactor(owner_id=owner_id, secret_id=info.id))
        await db.flush()
        uri = totp.otpauth_uri(secret, account)
        return TotpSetup(totp.to_base32(secret), uri, totp.qr_data_uri(uri))

    async def _check_totp(
        self, db: AsyncSession, owner_id: uuid.UUID, code: str, *, confirmed: bool
    ) -> bool:
        if self._vault is None:
            return False
        factor = await db.get(TotpFactor, owner_id, with_for_update=True)
        if factor is None or (factor.confirmed_at is not None) != confirmed:
            return False
        secret = bytes.fromhex(await self._vault.reveal(db, factor.secret_id, owner_id))
        step = totp.matching_step(secret, code, time.time(), factor.last_step)
        if step is None:
            return False
        factor.last_step = step
        if not confirmed:
            factor.confirmed_at = utcnow()
        await db.flush()
        return True

    async def confirm_totp(self, db: AsyncSession, owner_id: uuid.UUID, code: str) -> bool:
        return await self._check_totp(db, owner_id, code, confirmed=False)

    async def check_totp(self, db: AsyncSession, owner_id: uuid.UUID, code: str) -> bool:
        return await self._check_totp(db, owner_id, code, confirmed=True)

    async def disable_totp(self, db: AsyncSession, owner_id: uuid.UUID) -> bool:
        factor = await db.get(TotpFactor, owner_id, with_for_update=True)
        if factor is None:
            return False
        if self._vault is not None:
            await self._vault.delete(db, factor.secret_id, owner_id)
        await db.delete(factor)
        await self._drop_recovery_if_no_factor(db, owner_id)
        await db.flush()
        return True

    # ----- recovery codes ----------------------------------------------------------

    async def new_recovery_codes(self, db: AsyncSession, owner_id: uuid.UUID) -> list[str]:
        await db.execute(delete(RecoveryCode).where(RecoveryCode.owner_id == owner_id))
        codes = [_new_recovery_code() for _ in range(RECOVERY_CODES)]
        db.add_all(
            RecoveryCode(owner_id=owner_id, code_digest=tokens.digest(normalize_recovery(c)))
            for c in codes
        )
        await db.flush()
        return codes

    async def use_recovery_code(self, db: AsyncSession, owner_id: uuid.UUID, code: str) -> bool:
        result = await db.execute(
            update(RecoveryCode)
            .where(
                RecoveryCode.owner_id == owner_id,
                RecoveryCode.code_digest == tokens.digest(normalize_recovery(code)),
                RecoveryCode.used_at.is_(None),
            )
            .values(used_at=utcnow())
            .returning(RecoveryCode.id)
        )
        return result.scalar_one_or_none() is not None

    async def _drop_recovery_if_no_factor(self, db: AsyncSession, owner_id: uuid.UUID) -> None:
        await db.flush()
        if not await self.enabled(db, owner_id):
            await db.execute(delete(RecoveryCode).where(RecoveryCode.owner_id == owner_id))
            await db.execute(
                update(SecuritySettings)
                .where(SecuritySettings.owner_id == owner_id)
                .values(passkey_for_risky_approvals=False)
            )

    # ----- passkeys ----------------------------------------------------------------

    async def _passkeys(self, db: AsyncSession, owner_id: uuid.UUID) -> list[Passkey]:
        rows = await db.execute(select(Passkey).where(Passkey.owner_id == owner_id))
        return list(rows.scalars())

    async def registration_options(
        self, db: AsyncSession, owner_id: uuid.UUID, account: str
    ) -> tuple[str, str]:
        existing = await self._passkeys(db, owner_id)
        options = generate_registration_options(
            rp_id=self.rp_id,
            rp_name="SimAI",
            user_id=owner_id.bytes,
            user_name=account,
            user_display_name=account,
            timeout=WEBAUTHN_TIMEOUT_MS,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=[
                PublicKeyCredentialDescriptor(id=p.credential_id) for p in existing
            ],
        )
        token = await self.new_challenge(
            db, "passkey_register", owner_id=owner_id, ttl=WEBAUTHN_TTL, challenge=options.challenge
        )
        return token, options_to_json(options)

    async def register_passkey(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        token: str,
        credential: dict[str, Any],
        name: str,
    ) -> PasskeyInfo:
        row = await self.challenge(db, token, "passkey_register")
        if row is None or row.owner_id != owner_id or row.challenge is None:
            raise PasskeyError("The passkey request expired; try again")
        self.consume(row)
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=row.challenge,
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                require_user_verification=True,
            )
        except webauthn_errors.WebAuthnException as exc:
            raise PasskeyError("The passkey could not be verified") from exc
        clash = await db.execute(
            select(Passkey.id).where(Passkey.credential_id == verified.credential_id)
        )
        if clash.scalar_one_or_none() is not None:
            raise PasskeyError("This passkey is already registered")
        passkey = Passkey(
            owner_id=owner_id,
            credential_id=verified.credential_id,
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            name=name.strip()[:100] or "Passkey",
            backed_up=verified.credential_backed_up,
        )
        db.add(passkey)
        await db.flush()
        return _info(passkey)

    async def delete_passkey(
        self, db: AsyncSession, owner_id: uuid.UUID, passkey_id: uuid.UUID
    ) -> bool:
        result = await db.execute(
            delete(Passkey)
            .where(Passkey.id == passkey_id, Passkey.owner_id == owner_id)
            .returning(Passkey.id)
        )
        if result.scalar_one_or_none() is None:
            return False
        if not await self._passkeys(db, owner_id):
            await db.execute(
                update(SecuritySettings)
                .where(SecuritySettings.owner_id == owner_id)
                .values(passkey_for_risky_approvals=False)
            )
        await self._drop_recovery_if_no_factor(db, owner_id)
        return True

    async def authentication_options(
        self,
        db: AsyncSession,
        purpose: str,
        *,
        owner_id: uuid.UUID | None,
        data: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """``owner_id`` None: a discoverable (username-less) passkey sign-in."""
        allow = (
            [
                PublicKeyCredentialDescriptor(id=p.credential_id)
                for p in await self._passkeys(db, owner_id)
            ]
            if owner_id is not None
            else None
        )
        if owner_id is not None and not allow:
            raise PasskeyError("No passkey is registered")
        options = generate_authentication_options(
            rp_id=self.rp_id,
            timeout=WEBAUTHN_TIMEOUT_MS,
            allow_credentials=allow,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        token = await self.new_challenge(
            db, purpose, owner_id=owner_id, ttl=WEBAUTHN_TTL, challenge=options.challenge, data=data
        )
        return token, options_to_json(options)

    async def verify_passkey(
        self, db: AsyncSession, token: str, purpose: str, credential: dict[str, Any]
    ) -> PasskeyResult:
        row = await self.challenge(db, token, purpose)
        if row is None or row.challenge is None:
            raise PasskeyError("The passkey request expired; try again")
        self.consume(row)
        raw_id = credential.get("rawId") or credential.get("id")
        if not isinstance(raw_id, str):
            raise PasskeyError("The passkey could not be verified")
        try:
            credential_id = base64url_to_bytes(raw_id)
        except ValueError as exc:
            raise PasskeyError("The passkey could not be verified") from exc
        passkey = (
            await db.execute(
                select(Passkey).where(Passkey.credential_id == credential_id).with_for_update()
            )
        ).scalar_one_or_none()
        if passkey is None or (row.owner_id is not None and passkey.owner_id != row.owner_id):
            raise PasskeyError("This passkey is not registered")
        try:
            verified = verify_authentication_response(
                credential=credential,
                expected_challenge=row.challenge,
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                credential_public_key=passkey.public_key,
                credential_current_sign_count=passkey.sign_count,
                require_user_verification=True,
            )
        except webauthn_errors.WebAuthnException as exc:
            raise PasskeyError("The passkey could not be verified") from exc
        passkey.sign_count = verified.new_sign_count
        passkey.backed_up = verified.credential_backed_up
        passkey.last_used_at = utcnow()
        await db.flush()
        return PasskeyResult(passkey.owner_id, passkey.id, dict(row.data))

    # ----- operator reset ----------------------------------------------------------

    async def reset(self, db: AsyncSession, owner_id: uuid.UUID) -> None:
        """Remove every second factor (``python -m simai reset-mfa``)."""
        factor = await db.get(TotpFactor, owner_id)
        if factor is not None:
            if self._vault is not None:
                await self._vault.delete(db, factor.secret_id, owner_id)
            await db.delete(factor)
        await db.execute(delete(Passkey).where(Passkey.owner_id == owner_id))
        await db.execute(delete(RecoveryCode).where(RecoveryCode.owner_id == owner_id))
        await db.execute(delete(Challenge).where(Challenge.owner_id == owner_id))
        await db.execute(delete(SecuritySettings).where(SecuritySettings.owner_id == owner_id))
        await db.flush()


async def purge_challenges(db: AsyncSession, *, keep: timedelta = timedelta(days=1)) -> int:
    """Delete challenges that expired more than ``keep`` ago (the caller commits)."""
    result = await db.execute(
        delete(Challenge).where(Challenge.expires_at < utcnow() - keep).returning(Challenge.id)
    )
    return len(result.all())
