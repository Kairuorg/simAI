"""FastAPI dependencies: DB session, settings, authenticated session."""

from collections.abc import AsyncGenerator
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.api.middleware import SAFE_METHODS
from simai.auth import service as auth
from simai.core.config import Settings
from simai.runtime import Runtime

CSRF_HEADER = "X-CSRF-Token"


def session_cookie_name(settings: Settings) -> str:
    # __Host- prefix: browser enforces Secure, Path=/ and no Domain attribute.
    return "__Host-simai_session" if settings.cookie_secure else "simai_session"


def csrf_cookie_name(settings: Settings) -> str:
    return "__Host-simai_csrf" if settings.cookie_secure else "simai_csrf"


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


async def get_db(request: Request) -> AsyncGenerator[AsyncSession]:
    """Yield a session. Handlers commit explicitly; anything uncommitted is rolled back."""
    maker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with maker() as session:
        yield session


def get_runtime(request: Request) -> Runtime:
    return request.app.state.runtime


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


def session_policy(settings: Settings) -> auth.SessionPolicy:
    return auth.SessionPolicy(
        idle_ttl=timedelta(hours=settings.session_idle_ttl_hours),
        absolute_ttl=timedelta(hours=settings.session_absolute_ttl_hours),
    )


def api_error(status_code: int, error: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": error, "message": message})


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401, detail={"error": "unauthenticated", "message": "Login required"}
    )


async def require_session(
    request: Request, db: DbDep, settings: SettingsDep
) -> auth.AuthenticatedSession:
    token = request.cookies.get(session_cookie_name(settings))
    if not token:
        raise unauthorized()
    result = await auth.resolve_session(db, token, session_policy(settings))
    if result is None:
        raise unauthorized()
    if request.method not in SAFE_METHODS and not auth.csrf_valid(
        result.session, request.headers.get(CSRF_HEADER)
    ):
        raise HTTPException(
            status_code=403, detail={"error": "csrf_failed", "message": "CSRF check failed"}
        )
    return result


SessionDep = Annotated[auth.AuthenticatedSession, Depends(require_session)]
