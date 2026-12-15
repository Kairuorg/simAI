"""Second factors end to end: TOTP, recovery codes, passkeys, step-up, sessions."""

import base64
import time
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth.models import UserSession
from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.mfa import totp
from simai.mfa.models import Challenge, TotpFactor
from simai.runtime.admin import reset_mfa
from simai.vault.models import Secret
from tests.fakes import ScriptedProvider, call, reply
from tests.integration.conftest import PUBLIC_URL
from tests.integration.runtime_env import EMAIL, ORIGIN, PASSWORD, Env, running
from tests.support.soft_authenticator import SoftAuthenticator


def _client(env: Env) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env.app),
        base_url="http://testserver",
        headers={"Origin": ORIGIN},
    )


def _csrf(client: httpx.AsyncClient) -> None:
    client.headers["X-CSRF-Token"] = client.cookies["simai_csrf"]


async def _password_step(client: httpx.AsyncClient, password: str = PASSWORD) -> dict[str, Any]:
    resp = await client.post("/api/auth/login", json={"email": EMAIL, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _code(secret_b32: str, offset: int = 0) -> str:
    secret = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    return totp.code_at(secret, int(time.time() // 30) + offset)


async def _enable_totp(env: Env) -> tuple[str, list[str]]:
    setup = (await env.client.post("/api/security/totp/setup", headers=env.csrf)).json()
    resp = await env.client.post(
        "/api/security/totp/confirm", json={"code": _code(setup["secret"])}, headers=env.csrf
    )
    assert resp.status_code == 200, resp.text
    return setup["secret"], resp.json()["recovery_codes"]


async def _age_reauth(db: AsyncSession) -> None:
    await db.execute(update(UserSession).values(reauth_at=utcnow() - timedelta(hours=1)))
    await db.commit()


async def _add_passkey(env: Env, auth: SoftAuthenticator) -> dict[str, Any]:
    opts = (await env.client.post("/api/security/passkeys/options", headers=env.csrf)).json()
    resp = await env.client.post(
        "/api/security/passkeys",
        json={
            "challenge_token": opts["challenge_token"],
            "name": "Mac",
            "credential": auth.register(opts["options"]),
        },
        headers=env.csrf,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _soft() -> SoftAuthenticator:
    return SoftAuthenticator(origin=PUBLIC_URL, rp_id="localhost")


async def test_totp_setup_login_replay_and_storage(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        status = (await env.client.get("/api/security")).json()
        assert status["mfa_enabled"] is False and status["recommend_mfa"] is False

        setup = (await env.client.post("/api/security/totp/setup", headers=env.csrf)).json()
        assert setup["uri"].startswith("otpauth://totp/") and setup["qr"].startswith("data:")
        wrong = await env.client.post(
            "/api/security/totp/confirm", json={"code": "000000"}, headers=env.csrf
        )
        assert wrong.status_code == 422
        used = _code(setup["secret"])
        confirmed = await env.client.post(
            "/api/security/totp/confirm", json={"code": used}, headers=env.csrf
        )
        body = confirmed.json()
        assert body["totp"] is True and len(body["recovery_codes"]) == 10

        # The secret is sealed in the vault; nothing in the clear.
        factor = (await db.execute(select(TotpFactor))).scalar_one()
        sealed = await db.get(Secret, factor.secret_id)
        assert sealed is not None and sealed.kind == "totp"
        raw = base64.b32decode(setup["secret"] + "=" * (-len(setup["secret"]) % 8))
        assert raw not in sealed.ciphertext and raw.hex().encode() not in sealed.ciphertext

        async with _client(env) as other:
            step = await _password_step(other)
            assert step["mfa_required"] is True and "totp" in step["methods"]
            assert "simai_session" not in other.cookies
            assert (await other.get("/api/auth/me")).status_code == 401
            replay = await other.post(
                "/api/auth/mfa",
                json={"mfa_token": step["mfa_token"], "method": "totp", "code": used},
            )
            assert replay.status_code == 401  # the confirm code was already used
            ok = await other.post(
                "/api/auth/mfa",
                json={
                    "mfa_token": step["mfa_token"],
                    "method": "totp",
                    "code": _code(setup["secret"], 1),
                },
            )
            assert ok.status_code == 200, ok.text
            assert (await other.get("/api/auth/me")).json()["email"] == EMAIL
            # The pending step is single-use.
            again = await other.post(
                "/api/auth/mfa",
                json={
                    "mfa_token": step["mfa_token"],
                    "method": "totp",
                    "code": _code(setup["secret"], 1),
                },
            )
            assert again.status_code == 401

        actions = (await env.client.get("/api/activity/audit", params={"limit": 100})).json()
        names = [a["action"] for a in actions]
        assert {"auth.mfa_enabled", "auth.login_succeeded", "auth.login_failed"} <= set(names)
        assert all(setup["secret"] not in str(a) for a in actions)


async def test_recovery_codes_are_single_use(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        _, codes = await _enable_totp(env)
        for expected in (200, 401):
            async with _client(env) as other:
                step = await _password_step(other)
                resp = await other.post(
                    "/api/auth/mfa",
                    json={
                        "mfa_token": step["mfa_token"],
                        "method": "recovery",
                        "code": codes[0].lower(),
                    },
                )
                assert resp.status_code == expected
        assert (await env.client.get("/api/security")).json()["recovery_codes_left"] == 9
        names = [a["action"] for a in (await env.client.get("/api/activity/audit")).json()]
        assert "auth.recovery_used" in names


async def test_pending_login_limits_attempts_and_expires(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        secret, _ = await _enable_totp(env)
        async with _client(env) as other:
            step = await _password_step(other)
            for _ in range(5):
                bad = await other.post(
                    "/api/auth/mfa",
                    json={"mfa_token": step["mfa_token"], "method": "totp", "code": "000000"},
                )
                assert bad.status_code == 401
            late = await other.post(
                "/api/auth/mfa",
                json={"mfa_token": step["mfa_token"], "method": "totp", "code": _code(secret, 1)},
            )
            assert late.status_code == 401 and late.json()["error"] == "mfa_expired"

            step = await _password_step(other)
            await db.execute(update(Challenge).values(expires_at=utcnow() - timedelta(seconds=1)))
            await db.commit()
            expired = await other.post(
                "/api/auth/mfa",
                json={"mfa_token": step["mfa_token"], "method": "totp", "code": _code(secret, 1)},
            )
            assert expired.status_code == 401


async def test_sensitive_changes_need_a_recent_step_up(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        await _age_reauth(db)
        blocked = await env.client.post("/api/security/totp/setup", headers=env.csrf)
        assert blocked.status_code == 403 and blocked.json()["error"] == "reauth_required"
        # Without a second factor the password is the step-up.
        bad = await env.client.post(
            "/api/security/reauth", json={"password": "wrong"}, headers=env.csrf
        )
        assert bad.status_code == 401
        ok = await env.client.post(
            "/api/security/reauth", json={"password": PASSWORD}, headers=env.csrf
        )
        assert ok.status_code == 200 and ok.json()["reauth_until"]
        secret, _ = await _enable_totp(env)

        # With a second factor, the password alone is no longer enough.
        await _age_reauth(db)
        for path in ("/api/security/recovery-codes", "/api/security/password"):
            body = {"current_password": PASSWORD, "new_password": "another long password 42"}
            resp = await env.client.post(path, json=body, headers=env.csrf)
            assert resp.status_code == 403, path
        assert (await env.client.delete("/api/security/totp", headers=env.csrf)).status_code == 403
        weak = await env.client.post(
            "/api/security/reauth", json={"password": PASSWORD}, headers=env.csrf
        )
        assert weak.status_code == 401
        strong = await env.client.post(
            "/api/security/reauth", json={"code": _code(secret, 1)}, headers=env.csrf
        )
        assert strong.status_code == 200
        codes = await env.client.post("/api/security/recovery-codes", headers=env.csrf)
        assert len(codes.json()["recovery_codes"]) == 10


async def test_passkey_registration_and_sign_in(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        device = _soft()
        added = await _add_passkey(env, device)
        assert added["mfa_enabled"] is True and len(added["recovery_codes"]) == 10
        assert added["passkeys"][0]["name"] == "Mac"

        async def sign_in(auth: SoftAuthenticator, **kwargs: Any) -> httpx.Response:
            async with _client(env) as other:
                opts = (await other.post("/api/auth/passkey/options", json={})).json()
                assert (
                    "allowCredentials" not in opts["options"]
                    or not opts["options"]["allowCredentials"]
                )
                cred = auth.assert_(opts["options"], **kwargs)
                return await other.post(
                    "/api/auth/passkey",
                    json={"challenge_token": opts["challenge_token"], "credential": cred},
                )

        assert (await sign_in(device)).status_code == 200
        # Wrong origin, wrong relying party, no user verification, a cloned (replayed)
        # counter and an unknown key are all refused.
        assert (await sign_in(device, origin="https://evil.example")).status_code == 401
        assert (await sign_in(device, rp_id="evil.example")).status_code == 401
        device.user_verified = False
        assert (await sign_in(device)).status_code == 401
        device.user_verified = True
        clone = _soft()
        clone.credential_id, clone.key, clone.user_handle = (
            device.credential_id,
            device.key,
            device.user_handle,
        )
        assert (await sign_in(clone)).status_code == 401  # counter went backwards
        assert (await sign_in(_soft())).status_code == 401

        # A challenge is single-use.
        async with _client(env) as other:
            opts = (await other.post("/api/auth/passkey/options", json={})).json()
            body = {
                "challenge_token": opts["challenge_token"],
                "credential": device.assert_(opts["options"]),
            }
            assert (await other.post("/api/auth/passkey", json=body)).status_code == 200
            assert (await other.post("/api/auth/passkey", json=body)).status_code == 401

        # The password step now asks for a second factor; a passkey completes it.
        async with _client(env) as other:
            step = await _password_step(other)
            assert step["methods"] == ["passkey", "recovery"]
            opts = (
                await other.post("/api/auth/passkey/options", json={"mfa_token": step["mfa_token"]})
            ).json()
            assert len(opts["options"]["allowCredentials"]) == 1
            cred = device.assert_(opts["options"])
            resp = await other.post(
                "/api/auth/passkey",
                json={"challenge_token": opts["challenge_token"], "credential": cred},
            )
            assert resp.status_code == 200

        removed = await env.client.delete(
            f"/api/security/passkeys/{added['passkeys'][0]['id']}", headers=env.csrf
        )
        assert removed.json()["mfa_enabled"] is False
        assert removed.json()["recovery_codes_left"] == 0
        assert (await sign_in(device)).status_code == 401


async def test_risky_approvals_can_require_a_passkey_bound_to_the_action(
    settings: Settings, db: AsyncSession
) -> None:
    # Steps are global: both runs ask first, then each finishes after its decision.
    provider = ScriptedProvider(
        call("test_send_message", text="merhaba"),
        call("test_send_message", text="ikinci"),
        reply("ok"),
        reply("ok"),
    )
    async with running(settings, db, provider) as env:
        device = _soft()
        await _add_passkey(env, device)
        on = await env.client.put(
            "/api/security/settings", json={"passkey_for_risky_approvals": True}, headers=env.csrf
        )
        assert on.json()["passkey_for_risky_approvals"] is True

        _, run_a = await env.say("Mesaj gönder")
        await env.settle()
        _, run_b = await env.say("Bir mesaj daha gönder")
        await env.settle()
        a = (await env.run(run_a))["approvals"][0]["id"]
        b = (await env.run(run_b))["approvals"][0]["id"]

        plain = await env.client.post(f"/api/approvals/{a}/approve", headers=env.csrf)
        assert plain.status_code == 403 and plain.json()["error"] == "passkey_required"

        # A passkey proof made for approval B does not approve A.
        opts = (
            await env.client.post(f"/api/approvals/{b}/passkey-options", headers=env.csrf)
        ).json()
        proof = {
            "challenge_token": opts["challenge_token"],
            "credential": device.assert_(opts["options"]),
        }
        crossed = await env.client.post(f"/api/approvals/{a}/approve", json=proof, headers=env.csrf)
        assert crossed.status_code == 403

        opts = (
            await env.client.post(f"/api/approvals/{a}/passkey-options", headers=env.csrf)
        ).json()
        proof = {
            "challenge_token": opts["challenge_token"],
            "credential": device.assert_(opts["options"]),
        }
        ok = await env.client.post(f"/api/approvals/{a}/approve", json=proof, headers=env.csrf)
        assert ok.status_code == 200, ok.text
        # Rejecting never needs a passkey.
        assert (await env.decide(b, "reject")).status_code == 200
        await env.settle()


async def test_sessions_password_change_and_factor_changes_sign_others_out(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        async with _client(env) as other:
            assert "id" in await _password_step(other)
            listed = (await env.client.get("/api/security/sessions")).json()
            assert len(listed) == 2 and sum(s["current"] for s in listed) == 1
            mine = next(s for s in listed if s["current"])
            assert (
                await env.client.delete(f"/api/security/sessions/{mine['id']}", headers=env.csrf)
            ).status_code == 409
            theirs = next(s for s in listed if not s["current"])
            gone = await env.client.delete(
                f"/api/security/sessions/{theirs['id']}", headers=env.csrf
            )
            assert gone.status_code == 204
            assert (await other.get("/api/auth/me")).status_code == 401

        async with _client(env) as other:
            await _password_step(other)
            await _enable_totp(env)  # a new factor signs the other session out
            assert (await other.get("/api/auth/me")).status_code == 401
            assert (await env.client.get("/api/auth/me")).status_code == 200

        new = "another long password 42"
        wrong = await env.client.post(
            "/api/security/password",
            json={"current_password": "nope", "new_password": new},
            headers=env.csrf,
        )
        assert wrong.status_code == 422
        changed = await env.client.post(
            "/api/security/password",
            json={"current_password": PASSWORD, "new_password": new},
            headers=env.csrf,
        )
        assert changed.status_code == 204
        async with _client(env) as other:
            old = await other.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
            assert old.status_code == 401
            assert (await _password_step(other, new))["mfa_required"] is True
        names = {a["action"] for a in (await env.client.get("/api/activity/audit")).json()}
        assert {"auth.password_changed", "auth.sessions_revoked", "auth.logout"} - names == {
            "auth.logout"
        }


async def test_operator_reset_removes_factors_and_sessions(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        await _enable_totp(env)
        await _add_passkey(env, _soft())
        assert await reset_mfa(settings, EMAIL) is True
        assert await reset_mfa(settings, "nobody@example.com") is False
        assert (await env.client.get("/api/auth/me")).status_code == 401
        async with _client(env) as other:
            assert "id" in await _password_step(other)  # no second step any more
            _csrf(other)
            status = (await other.get("/api/security")).json()
            assert status["mfa_enabled"] is False and status["recovery_codes_left"] == 0
        count = await db.execute(text("SELECT count(*) FROM secrets WHERE kind = 'totp'"))
        assert count.scalar_one() == 0
