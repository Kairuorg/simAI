"""Web Push: the owner's VAPID public key, browser subscriptions and a test push."""

import uuid
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.audit import service as audit
from simai.notify import webpush
from simai.notify.models import PushSubscription
from simai.notify.push import EndpointRejectedError, PushUnavailableError, WebPush
from simai.runtime import Runtime

router = APIRouter(prefix="/api/push", tags=["push"])

TEST_TEXT = {
    "tr": "SimAI bildirimleri bu cihazda a\u00e7\u0131k.",
    "en": "SimAI notifications are on for this device.",
}


class Keys(BaseModel):
    p256dh: str = Field(min_length=80, max_length=128)
    auth: str = Field(min_length=16, max_length=32)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=12, max_length=1024)
    keys: Keys
    label: str = Field(default="", max_length=100)


class EndpointIn(BaseModel):
    endpoint: str = Field(min_length=12, max_length=1024)


class TestIn(BaseModel):
    endpoint: str | None = Field(default=None, max_length=1024)


def _push(runtime: Runtime) -> WebPush:
    push = runtime.push
    if push is None or not push.available:
        raise api_error(503, "push_unavailable", "Web Push needs a master key (vault).")
    return push


def subscription_out(sub: PushSubscription, current_endpoint: str | None = None) -> dict[str, Any]:
    # The endpoint is a capability URL: show only the push service's host.
    return {
        "id": str(sub.id),
        "label": sub.label,
        "service": urlsplit(sub.endpoint).hostname,
        "created_at": sub.created_at.isoformat(),
        "last_success_at": sub.last_success_at.isoformat() if sub.last_success_at else None,
        "failures": sub.failures,
        "this_device": current_endpoint is not None and sub.endpoint == current_endpoint,
    }


@router.get("/key")
async def public_key(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, str]:
    push = _push(runtime)
    try:
        key = await push.public_key(db, current.user.id)
    except PushUnavailableError as exc:
        raise api_error(503, "push_unavailable", str(exc)) from exc
    await db.commit()
    return {"public_key": key}


@router.get("/subscriptions")
async def list_subscriptions(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    push = _push(runtime)
    subs = await push.list(db, current.user.id)
    return {"subscriptions": [subscription_out(s) for s in subs]}


@router.post("/subscriptions", status_code=status.HTTP_201_CREATED)
async def subscribe(
    body: SubscriptionIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    push = _push(runtime)
    try:
        sub = await push.subscribe(
            db,
            current.user.id,
            endpoint=body.endpoint,
            p256dh=body.keys.p256dh,
            auth=body.keys.auth,
            label=body.label or (current.session.user_agent or "")[:60],
        )
    except (EndpointRejectedError, webpush.WebPushError) as exc:
        raise api_error(422, "invalid_subscription", str(exc)) from exc
    await audit.record(
        db,
        action="push.subscribed",
        actor="user",
        owner_id=current.user.id,
        target=str(sub.id),
        details={"service": urlsplit(sub.endpoint).hostname},
    )
    await db.commit()
    return subscription_out(sub, body.endpoint)


async def _removed(db: DbDep, owner_id: uuid.UUID, how: str) -> None:
    await audit.record(
        db, action="push.unsubscribed", actor="user", owner_id=owner_id, details={"by": how}
    )
    await db.commit()


@router.post("/subscriptions/remove", status_code=status.HTTP_204_NO_CONTENT)
async def unsubscribe_endpoint(
    body: EndpointIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    """Called by the browser that turns push off (it knows its own endpoint)."""
    push = _push(runtime)
    if await push.unsubscribe(db, current.user.id, endpoint=body.endpoint):
        await _removed(db, current.user.id, "endpoint")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unsubscribe_id(
    subscription_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    """Remove another device from the list."""
    push = _push(runtime)
    if not await push.unsubscribe(db, current.user.id, subscription_id=subscription_id):
        raise api_error(404, "not_found", "Subscription not found")
    await _removed(db, current.user.id, "id")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/test")
async def test_push(
    body: TestIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    """Send a test push now (ignores quiet hours: the owner asked for it)."""
    push = _push(runtime)
    subs = await push.list(db, current.user.id)
    target = None
    if body.endpoint is not None:
        target = next((s.id for s in subs if s.endpoint == body.endpoint), None)
        if target is None:
            raise api_error(404, "not_found", "This device is not subscribed")
    if not subs:
        raise api_error(409, "no_subscriptions", "No device is subscribed")
    title = TEST_TEXT.get(current.user.locale, TEST_TEXT["tr"])
    payload = {"id": f"test-{uuid.uuid4()}", "title": title, "link": "/notifications"}
    result = await push.send(current.user.id, payload, urgency="normal", subscription_id=target)
    return {"sent": result.sent, "failed": result.failed, "removed": result.removed}
