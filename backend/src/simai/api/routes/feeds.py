"""RSS/Atom feeds: add (fetched once through the SSRF guard), list, change, remove, items."""

import uuid
from typing import Any

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.audit import service as audit
from simai.feeds.models import Feed, FeedItem
from simai.feeds.service import MAX_INTERVAL_MINUTES, MIN_INTERVAL_MINUTES, FeedError

router = APIRouter(prefix="/api/feeds", tags=["feeds"])

MESSAGES = {
    "invalid_url": "Not a valid feed URL",
    "scheme_not_allowed": "Only https feed URLs are allowed",
    "blocked_address": "This address is not reachable from SimAI (private or local network)",
    "dns_failed": "The host name could not be resolved",
    "timeout": "The feed did not answer in time",
    "connect_failed": "The feed could not be reached",
    "too_large": "The feed is too large",
    "too_many_redirects": "Too many redirects",
    "unexpected_content_type": "This is a web page, not a feed",
    "not_a_feed": "This is not an RSS or Atom feed",
    "duplicate": "This feed is already added",
    "too_many_feeds": "Feed limit reached",
    "invalid_interval": "Invalid interval",
}


class FeedIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    interval_minutes: int = Field(default=60, ge=MIN_INTERVAL_MINUTES, le=MAX_INTERVAL_MINUTES)


class FeedPatch(BaseModel):
    interval_minutes: int | None = Field(
        default=None, ge=MIN_INTERVAL_MINUTES, le=MAX_INTERVAL_MINUTES
    )
    paused: bool | None = None


def _feed_error(exc: FeedError) -> Exception:
    if exc.code.startswith("http_"):
        return api_error(422, "feed_unreachable", f"The feed answered {exc.code[5:]}")
    code = exc.code if exc.code in MESSAGES else "connect_failed"
    return api_error(422, code, MESSAGES[code])


def feed_out(feed: Feed, items: int = 0) -> dict[str, Any]:
    return {
        "id": str(feed.id),
        "url": feed.url,
        "title": feed.title,
        "site_link": feed.site_link,
        "interval_minutes": feed.interval_minutes,
        "status": feed.status,
        "last_error": feed.last_error,
        "last_polled_at": feed.last_polled_at.isoformat() if feed.last_polled_at else None,
        "items": items,
    }


def item_out(item: FeedItem, feed_title: str) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "feed_id": str(item.feed_id),
        "feed_title": feed_title,
        "title": item.title,
        "link": item.link,
        "summary": item.summary,
        "published_at": item.published_at.isoformat() if item.published_at else None,
    }


@router.get("")
async def list_feeds(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> list[dict[str, Any]]:
    rows = await runtime.feeds.list_for_owner(db, current.user.id)
    return [feed_out(feed, n) for feed, n in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_feed(
    body: FeedIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        feed = await runtime.feeds.add(db, current.user.id, body.url, body.interval_minutes)
    except FeedError as exc:
        raise _feed_error(exc) from exc
    await audit.record(
        db,
        action="feed.added",
        actor="user",
        owner_id=current.user.id,
        target=f"feed:{feed.id}",
        details={},
    )
    await db.commit()
    rows = await runtime.feeds.list_for_owner(db, current.user.id)
    return next(feed_out(f, n) for f, n in rows if f.id == feed.id)


@router.patch("/{feed_id}")
async def update_feed(
    feed_id: uuid.UUID, body: FeedPatch, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    feed = await runtime.feeds.update(
        db,
        current.user.id,
        feed_id,
        interval_minutes=body.interval_minutes,
        paused=body.paused,
    )
    if feed is None:
        raise api_error(404, "not_found", "Feed not found")
    await db.commit()
    return feed_out(feed)


@router.post("/{feed_id}/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh_feed(
    feed_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, str]:
    feed = await runtime.feeds.get(db, current.user.id, feed_id)
    if feed is None:
        raise api_error(404, "not_found", "Feed not found")
    await runtime.feeds.refresh(db, feed)
    await db.commit()
    return {"status": "queued"}


@router.delete("/{feed_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_feed(
    feed_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    if not await runtime.feeds.remove(db, current.user.id, feed_id):
        raise api_error(404, "not_found", "Feed not found")
    await audit.record(
        db,
        action="feed.removed",
        actor="user",
        owner_id=current.user.id,
        target=f"feed:{feed_id}",
        details={},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/items")
async def list_items(
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    feed_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, Any]]:
    rows = await runtime.feeds.items(db, current.user.id, feed_id=feed_id, query=q, limit=limit)
    return [item_out(item, title) for item, title in rows]
