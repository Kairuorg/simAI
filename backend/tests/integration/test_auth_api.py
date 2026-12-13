from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth import service as auth
from simai.auth import tokens
from simai.auth.models import SetupToken, User, UserSession
from simai.core.clock import utcnow

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery staple"
EMAIL = "owner@example.com"


async def _code(db: AsyncSession) -> str:
    code = await auth.issue_setup_token(db, timedelta(minutes=10))
    await db.commit()
    assert code is not None
    return code


async def _setup(client: httpx.AsyncClient, db: AsyncSession) -> httpx.Response:
    resp = await client.post(
        "/api/setup",
        json={"setup_code": await _code(db), "email": EMAIL, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    return resp


def _csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["simai_csrf"]}


async def test_health_and_ready(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/health")).json() == {"status": "ok"}
    assert (await client.get("/api/health/ready")).json() == {"status": "ready"}


async def test_security_headers(client: httpx.AsyncClient) -> None:
    resp = await client.get("/api/health")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]


async def test_openapi_hidden_outside_dev(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/openapi.json")).status_code == 404
    assert (await client.get("/api/docs")).status_code == 404


async def test_setup_status_initially_required(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/setup/status")).json() == {"setup_required": True}


async def test_setup_wrong_code_rejected(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _code(db)
    resp = await client.post(
        "/api/setup",
        json={"setup_code": "AAAA-BBBB-CCCC-DDDD", "email": EMAIL, "password": PASSWORD},
    )
    assert resp.status_code == 403
    assert resp.json()["error"] == "invalid_setup_code"
    assert (await client.get("/api/setup/status")).json()["setup_required"] is True


async def test_setup_expired_code_rejected(client: httpx.AsyncClient, db: AsyncSession) -> None:
    code = await _code(db)
    await db.execute(update(SetupToken).values(expires_at=utcnow() - timedelta(seconds=1)))
    await db.commit()
    resp = await client.post(
        "/api/setup", json={"setup_code": code, "email": EMAIL, "password": PASSWORD}
    )
    assert resp.status_code == 403


async def test_new_code_invalidates_previous(client: httpx.AsyncClient, db: AsyncSession) -> None:
    old = await _code(db)
    await _code(db)
    resp = await client.post(
        "/api/setup", json={"setup_code": old, "email": EMAIL, "password": PASSWORD}
    )
    assert resp.status_code == 403


async def test_setup_rejects_weak_password(client: httpx.AsyncClient, db: AsyncSession) -> None:
    resp = await client.post(
        "/api/setup", json={"setup_code": await _code(db), "email": EMAIL, "password": "short"}
    )
    assert resp.status_code == 422


async def test_setup_rejects_unknown_timezone(client: httpx.AsyncClient, db: AsyncSession) -> None:
    resp = await client.post(
        "/api/setup",
        json={
            "setup_code": await _code(db),
            "email": EMAIL,
            "password": PASSWORD,
            "timezone": "Mars/Olympus",
        },
    )
    assert resp.status_code == 422


async def test_setup_success_logs_in(client: httpx.AsyncClient, db: AsyncSession) -> None:
    resp = await _setup(client, db)
    assert resp.json()["email"] == EMAIL
    set_cookies = resp.headers.get_list("set-cookie")
    session_cookie = next(c for c in set_cookies if c.startswith("simai_session="))
    csrf_cookie = next(c for c in set_cookies if c.startswith("simai_csrf="))
    assert "HttpOnly" in session_cookie
    assert "samesite=lax" in session_cookie.lower()
    assert "HttpOnly" not in csrf_cookie
    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["locale"] == "tr"
    assert (await client.get("/api/setup/status")).json()["setup_required"] is False


async def test_setup_code_is_single_use(client: httpx.AsyncClient, db: AsyncSession) -> None:
    code = await _code(db)
    body = {"setup_code": code, "email": EMAIL, "password": PASSWORD}
    assert (await client.post("/api/setup", json=body)).status_code == 201
    assert (await client.post("/api/setup", json=body)).status_code == 403
    # No new codes are issued once an account exists.
    assert await auth.issue_setup_token(db, timedelta(minutes=5)) is None


async def test_second_account_refused_even_with_valid_token(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await _setup(client, db)
    forged = "ZZZZ-ZZZZ-ZZZZ-ZZZZ"
    db.add(
        SetupToken(token_digest=tokens.digest(forged), expires_at=utcnow() + timedelta(minutes=5))
    )
    await db.commit()
    resp = await client.post(
        "/api/setup", json={"setup_code": forged, "email": "x@example.com", "password": PASSWORD}
    )
    assert resp.status_code == 409
    assert len((await db.execute(select(User))).scalars().all()) == 1


async def test_session_token_not_stored_in_plaintext(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await _setup(client, db)
    token = client.cookies["simai_session"]
    ids = (await db.execute(select(UserSession.id))).scalars().all()
    assert token not in ids
    assert tokens.digest(token) in ids


async def test_login_logout_flow(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _setup(client, db)
    client.cookies.clear()
    assert (await client.get("/api/auth/me")).status_code == 401

    resp = await client.post("/api/auth/login", json={"email": EMAIL.upper(), "password": PASSWORD})
    assert resp.status_code == 200
    assert (await client.get("/api/auth/me")).status_code == 200

    # Logout without the CSRF token is refused.
    assert (await client.post("/api/auth/logout")).status_code == 403
    assert (await client.post("/api/auth/logout", headers=_csrf(client))).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_logged_out_session_cannot_be_replayed(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await _setup(client, db)
    stolen = client.cookies["simai_session"]
    await client.post("/api/auth/logout", headers=_csrf(client))
    client.cookies.set("simai_session", stolen)
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_login_failures_are_generic(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _setup(client, db)
    client.cookies.clear()
    wrong_pw = await client.post(
        "/api/auth/login", json={"email": EMAIL, "password": "nope-nope-nope"}
    )
    no_user = await client.post(
        "/api/auth/login", json={"email": "ghost@example.com", "password": PASSWORD}
    )
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


async def test_login_rotates_presented_session(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _setup(client, db)
    first = client.cookies["simai_session"]
    await client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert client.cookies["simai_session"] != first
    row = (
        await db.execute(select(UserSession).where(UserSession.id == tokens.digest(first)))
    ).scalar_one()
    assert row.revoked_at is not None


async def test_idle_session_expires(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _setup(client, db)
    await db.execute(update(UserSession).values(last_seen_at=utcnow() - timedelta(days=30)))
    await db.commit()
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_absolute_session_expiry(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _setup(client, db)
    await db.execute(update(UserSession).values(expires_at=utcnow() - timedelta(seconds=1)))
    await db.commit()
    assert (await client.get("/api/auth/me")).status_code == 401


@pytest.mark.parametrize("headers", [{"Origin": "https://evil.example"}, {"Origin": ""}])
async def test_cross_origin_writes_rejected(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    resp = await client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, headers=headers
    )
    assert resp.status_code == 403
    assert resp.json()["error"] == "forbidden_origin"


async def test_missing_origin_rejected(app: object) -> None:
    transport = httpx.ASGITransport(app=app)  # pyright: ignore[reportArgumentType]
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        resp = await c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert resp.status_code == 403


async def test_login_rate_limited(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await _setup(client, db)
    codes = [
        (
            await client.post(
                "/api/auth/login", json={"email": EMAIL, "password": "wrong-password-x"}
            )
        ).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429


async def test_validation_errors_do_not_echo_input(client: httpx.AsyncClient) -> None:
    secret = "my-very-secret-password-value"
    resp = await client.post("/api/setup", json={"password": secret})
    assert resp.status_code == 422
    assert secret not in resp.text
