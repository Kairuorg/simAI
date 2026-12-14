"""Integrations (Google OAuth connect/callback/check/disconnect) and the daily briefing."""

import uuid
from typing import Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from simai.api.deps import (
    DbDep,
    RuntimeDep,
    SessionDep,
    SettingsDep,
    api_error,
    session_cookie_name,
    session_policy,
)
from simai.auth import service as auth
from simai.integrations.errors import (
    IntegrationUnavailableError,
    NotConfiguredError,
    NotConnectedError,
    OAuthFlowError,
    ReauthRequiredError,
)
from simai.integrations.google import PROVIDER as GOOGLE
from simai.integrations.service import integration_out
from simai.workflows.briefing import WORKFLOW as BRIEFING

router = APIRouter(prefix="/api", tags=["integrations"])
PROVIDERS = (GOOGLE,)


def _page(settings: Any, **query: str) -> RedirectResponse:
    """Back to the Integrations page on our own origin (never a caller-supplied URL)."""
    url = settings.public_url.rstrip("/") + "/integrations?" + urlencode(query)
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/integrations")
async def list_integrations(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    connected = {
        i.provider: i for i in await runtime.integrations.list_for_owner(db, current.user.id)
    }
    return {
        "providers": [
            {
                "provider": provider,
                "configured": runtime.integrations.configured(provider),
                "connection": integration_out(connected[provider])
                if provider in connected
                else None,
            }
            for provider in PROVIDERS
        ]
    }


class ConnectIn(BaseModel):
    capabilities: list[Literal["calendar", "gmail"]] = Field(
        default_factory=lambda: ["calendar"], min_length=1, max_length=2
    )


@router.post("/integrations/{provider}/connect")
async def connect(
    provider: str,
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    body: ConnectIn | None = None,
) -> dict[str, str]:
    capabilities = (body or ConnectIn()).capabilities
    try:
        url = await runtime.integrations.start(db, current.user.id, provider, capabilities)
    except NotConfiguredError as exc:
        raise api_error(409, "not_configured", "This integration is not configured") from exc
    await db.commit()
    return {"url": url}


@router.get("/integrations/{provider}/callback")
async def callback(
    provider: str,
    request: Request,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """The provider redirects the browser here. The session cookie (SameSite=Lax) and
    the single-use ``state`` bound to this owner authenticate the request."""
    token = request.cookies.get(session_cookie_name(settings))
    current = await auth.resolve_session(db, token, session_policy(settings)) if token else None
    if current is None:
        return _page(settings, error="session")
    try:
        await runtime.integrations.complete(
            db, current.user.id, provider, state=state, code=code, error=error
        )
    except OAuthFlowError as exc:
        await db.commit()  # the state is consumed even when the flow fails
        return _page(settings, error=exc.code)
    except NotConfiguredError:
        return _page(settings, error="not_configured")
    await db.commit()
    return _page(settings, connected=provider)


@router.post("/integrations/{integration_id}/check")
async def check(
    integration_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    owner_id = current.user.id
    owned = {i.id: i.provider for i in await runtime.integrations.list_for_owner(db, owner_id)}
    if integration_id not in owned:
        raise api_error(404, "not_found", "Integration not found")
    await db.commit()  # end this transaction: the check refreshes in its own
    try:
        await runtime.integrations.check(owner_id, owned[integration_id])
    except (ReauthRequiredError, NotConnectedError) as exc:
        raise api_error(409, "reauth_required", "Access expired: connect again") from exc
    except IntegrationUnavailableError as exc:
        raise api_error(502, "unavailable", "The provider is not reachable right now") from exc
    except NotConfiguredError as exc:
        raise api_error(409, "not_configured", "This integration is not configured") from exc
    db.expire_all()
    refreshed = {i.id: i for i in await runtime.integrations.list_for_owner(db, owner_id)}
    return integration_out(refreshed[integration_id])


@router.delete("/integrations/{integration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    integration_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    if not await runtime.integrations.disconnect(db, current.user.id, integration_id):
        raise api_error(404, "not_found", "Integration not found")
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/briefings/latest")
async def latest_briefing(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    record = await runtime.workflows.latest(db, current.user.id, BRIEFING)
    if record is None:
        return {"briefing": None}
    return {
        "briefing": {
            "id": str(record.id),
            "title": record.result.get("title", ""),
            "body": record.result.get("body", ""),
            "summary": record.result.get("summary"),
            "created_at": record.created_at.isoformat(),
        }
    }
