"""Feeds: add, poll (conditional GET through the SSRF guard), store items, emit events.

Polling: the scheduler enqueues one ``feed.poll`` job per due feed; the worker fetches
outside any transaction, then stores new items and hands each one to the ``sink`` (the
composition root turns it into a ``simai.feed.item`` event with source ``rss``, so runs
it triggers are tainted) in one transaction. The first fetch when a feed is added only
records what is already there: no events for old items.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.core.clock import utcnow
from simai.core.ids import uuid7
from simai.core.netguard import NetGuard, OutboundError
from simai.feeds.models import Feed, FeedItem
from simai.feeds.parser import FeedParseError, ParsedFeed, ParsedItem, parse_feed
from simai.jobs import queue as jobs
from simai.jobs.models import Job

POLL_JOB = "feed.poll"
ITEM_EVENT = "simai.feed.item"
MIN_INTERVAL_MINUTES = 15
MAX_INTERVAL_MINUTES = 24 * 60
MAX_NEW_PER_POLL = 50
MAX_ITEMS_PER_FEED = 500
RETENTION = timedelta(days=30)
STALE = timedelta(days=7)  # a "new" item older than this triggers no event
MAX_BACKOFF = timedelta(hours=24)
SCHEDULE_BATCH = 50
FEED_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/atom+xml",
        "application/rdf+xml",
        "application/x-rss+xml",
        "application/xml",
        "text/xml",
        "text/plain",
        "application/octet-stream",
        "",
    }
)

ItemSink = Callable[[AsyncSession, Feed, FeedItem], Awaitable[object]]


class FeedError(Exception):
    """A feed could not be added or changed. ``code`` is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class _Fetched:
    status: int
    etag: str | None
    last_modified: str | None
    feed: ParsedFeed | None


async def _no_sink(db: AsyncSession, feed: Feed, item: FeedItem) -> None:
    return None


class Feeds:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        guard: NetGuard,
        *,
        sink: ItemSink = _no_sink,
        max_feeds: int = 50,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.guard = guard
        self.sink = sink
        self.max_feeds = max_feeds
        self._clock = clock

    # ----- fetching ---------------------------------------------------------------

    async def _fetch(self, url: str, etag: str | None, last_modified: str | None) -> _Fetched:
        headers = {
            "accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.1"
        }
        if etag:
            headers["if-none-match"] = etag
        if last_modified:
            headers["if-modified-since"] = last_modified
        response = await self.guard.fetch("GET", url, headers=headers, accept_types=FEED_TYPES)
        if response.status == 304:
            return _Fetched(304, etag, last_modified, None)
        if response.status != 200:
            raise OutboundError(f"http_{response.status}")
        try:
            parsed = parse_feed(response.content)
        except FeedParseError as exc:
            raise OutboundError("not_a_feed") from exc
        return _Fetched(
            200,
            (response.headers.get("etag") or "")[:200] or None,
            (response.headers.get("last-modified") or "")[:100] or None,
            parsed,
        )

    # ----- owner actions ----------------------------------------------------------

    async def add(
        self, db: AsyncSession, owner_id: uuid.UUID, url: str, interval_minutes: int = 60
    ) -> Feed:
        url = url.strip()
        interval = _interval(interval_minutes)
        try:
            self.guard.check_url(url)
        except OutboundError as exc:
            raise FeedError(exc.code) from exc
        count = (
            await db.execute(select(func.count()).where(Feed.owner_id == owner_id))
        ).scalar_one()
        if count >= self.max_feeds:
            raise FeedError("too_many_feeds")
        exists = await db.scalar(select(Feed.id).where(Feed.owner_id == owner_id, Feed.url == url))
        if exists is not None:
            raise FeedError("duplicate")
        try:
            fetched = await self._fetch(url, None, None)
        except OutboundError as exc:
            raise FeedError(exc.code) from exc
        assert fetched.feed is not None  # noqa: S101 - a first fetch is never a 304
        now = self._clock()
        feed = Feed(
            owner_id=owner_id,
            url=url,
            title=fetched.feed.title or (self.guard.check_url(url).host)[:300],
            site_link=fetched.feed.link,
            etag=fetched.etag,
            last_modified=fetched.last_modified,
            interval_minutes=interval,
            status="active",
            failures=0,
            last_polled_at=now,
            next_poll_at=now + timedelta(minutes=interval),
            created_at=now,
        )
        db.add(feed)
        await db.flush()
        await self._store(db, feed, fetched.feed.items, emit=False)
        return feed

    async def get(self, db: AsyncSession, owner_id: uuid.UUID, feed_id: uuid.UUID) -> Feed | None:
        return await db.scalar(select(Feed).where(Feed.id == feed_id, Feed.owner_id == owner_id))

    async def update(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        feed_id: uuid.UUID,
        *,
        interval_minutes: int | None = None,
        paused: bool | None = None,
    ) -> Feed | None:
        feed = await self.get(db, owner_id, feed_id)
        if feed is None:
            return None
        now = self._clock()
        if interval_minutes is not None:
            feed.interval_minutes = _interval(interval_minutes)
            feed.next_poll_at = now + timedelta(minutes=feed.interval_minutes)
        if paused is True:
            feed.status = "paused"
            feed.next_poll_at = None
        elif paused is False and feed.status == "paused":
            feed.status = "active"
            feed.failures = 0
            feed.last_error = None
            feed.next_poll_at = now
        return feed

    async def remove(self, db: AsyncSession, owner_id: uuid.UUID, feed_id: uuid.UUID) -> bool:
        result = await db.execute(
            delete(Feed).where(Feed.id == feed_id, Feed.owner_id == owner_id).returning(Feed.id)
        )
        return result.first() is not None

    async def list_for_owner(self, db: AsyncSession, owner_id: uuid.UUID) -> list[tuple[Feed, int]]:
        counts = (
            select(FeedItem.feed_id, func.count().label("n"))
            .where(FeedItem.owner_id == owner_id)
            .group_by(FeedItem.feed_id)
            .subquery()
        )
        rows = await db.execute(
            select(Feed, func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.feed_id == Feed.id)
            .where(Feed.owner_id == owner_id)
            .order_by(Feed.created_at)
        )
        return [(feed, int(n)) for feed, n in rows.all()]

    async def items(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        feed_id: uuid.UUID | None = None,
        query: str | None = None,
        since: datetime | None = None,
        limit: int = 50,
    ) -> list[tuple[FeedItem, str]]:
        stmt = (
            select(FeedItem, Feed.title)
            .join(Feed, Feed.id == FeedItem.feed_id)
            .where(FeedItem.owner_id == owner_id)
        )
        if feed_id is not None:
            stmt = stmt.where(FeedItem.feed_id == feed_id)
        if query:
            pattern = f"%{_escape_like(query)}%"
            stmt = stmt.where(
                FeedItem.title.ilike(pattern, escape="\\")
                | FeedItem.summary.ilike(pattern, escape="\\")
            )
        if since is not None:
            stmt = stmt.where(func.coalesce(FeedItem.published_at, FeedItem.created_at) >= since)
        stmt = stmt.order_by(
            func.coalesce(FeedItem.published_at, FeedItem.created_at).desc(), FeedItem.id.desc()
        ).limit(max(1, min(limit, 200)))
        return [(item, title) for item, title in (await db.execute(stmt)).all()]

    async def refresh(self, db: AsyncSession, feed: Feed) -> None:
        """Poll now (owner asked)."""
        await jobs.enqueue(
            db,
            POLL_JOB,
            {"feed_id": str(feed.id)},
            owner_id=feed.owner_id,
            dedupe_key=f"feed:{feed.id}:manual:{int(self._clock().timestamp())}",
        )

    # ----- scheduler and worker ---------------------------------------------------

    async def schedule_due(self) -> int:
        """Enqueue a poll for every due feed (scheduler leader only)."""
        now = self._clock()
        async with self._sessionmaker() as db:
            due = list(
                (
                    await db.execute(
                        select(Feed)
                        .where(Feed.status != "paused", Feed.next_poll_at <= now)
                        .order_by(Feed.next_poll_at)
                        .limit(SCHEDULE_BATCH)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for feed in due:
                # Provisional; the poll sets the real next time (or a backoff).
                feed.next_poll_at = now + timedelta(minutes=feed.interval_minutes)
                await jobs.enqueue(
                    db,
                    POLL_JOB,
                    {"feed_id": str(feed.id)},
                    owner_id=feed.owner_id,
                    dedupe_key=f"feed:{feed.id}:{int(now.timestamp())}",
                )
            await db.commit()
        return len(due)

    async def handle_job(self, job: Job) -> None:
        """``feed.poll``."""
        await self.poll(uuid.UUID(str(job.payload["feed_id"])))

    async def poll(self, feed_id: uuid.UUID) -> dict[str, Any]:
        """Fetch one feed and store what is new. Returns counts (for tests and logs)."""
        async with self._sessionmaker() as db:
            feed = await db.get(Feed, feed_id)
            if feed is None or feed.status == "paused":
                return {"skipped": True}
            url, etag, last_modified = feed.url, feed.etag, feed.last_modified
        # Network outside any transaction.
        error: str | None = None
        fetched: _Fetched | None = None
        try:
            fetched = await self._fetch(url, etag, last_modified)
        except OutboundError as exc:
            error = exc.code
        async with self._sessionmaker() as db:
            feed = await db.get(Feed, feed_id, with_for_update=True)
            if feed is None:
                return {"skipped": True}
            now = self._clock()
            feed.last_polled_at = now
            new = 0
            if fetched is None:
                feed.failures += 1
                feed.status = "error"
                feed.last_error = error
                backoff = timedelta(minutes=feed.interval_minutes) * 2 ** min(feed.failures, 6)
                feed.next_poll_at = now + min(backoff, MAX_BACKOFF)
            else:
                feed.failures = 0
                feed.status = "active"
                feed.last_error = None
                feed.next_poll_at = now + timedelta(minutes=feed.interval_minutes)
                if fetched.feed is not None:
                    feed.etag, feed.last_modified = fetched.etag, fetched.last_modified
                    if fetched.feed.title:
                        feed.title = fetched.feed.title
                    new = await self._store(db, feed, fetched.feed.items, emit=True)
            await db.commit()
        return {"new": new, "error": error}

    async def _store(
        self, db: AsyncSession, feed: Feed, items: list[ParsedItem], *, emit: bool
    ) -> int:
        """Insert unseen items (newest first, at most MAX_NEW_PER_POLL); emit events."""
        now = self._clock()
        fresh = [i for i in items if i.published_at is None or now - i.published_at < RETENTION]
        fresh.sort(key=lambda i: i.published_at or now, reverse=True)
        stored = 0
        for parsed in fresh:
            if stored >= MAX_NEW_PER_POLL:
                break
            row_id = await db.scalar(
                insert(FeedItem)
                .values(
                    id=uuid7(),
                    owner_id=feed.owner_id,
                    feed_id=feed.id,
                    guid_hash=parsed.guid_hash,
                    title=parsed.title,
                    link=parsed.link,
                    summary=parsed.summary,
                    published_at=parsed.published_at,
                    created_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_feed_items_feed_id_guid_hash")
                .returning(FeedItem.id)
            )
            if row_id is None:
                continue
            stored += 1
            stale = parsed.published_at is not None and now - parsed.published_at > STALE
            if emit and not stale:
                item = await db.get(FeedItem, row_id)
                if item is not None:
                    await self.sink(db, feed, item)
        return stored

    async def purge(self, db: AsyncSession) -> None:
        """Dated items older than RETENTION go (they are never stored again, see _store);
        undated ones stay while the feed may still list them. Each feed keeps at most
        MAX_ITEMS_PER_FEED items."""
        cutoff = self._clock() - RETENTION
        await db.execute(
            delete(FeedItem).where(FeedItem.published_at < cutoff, FeedItem.created_at < cutoff)
        )
        ranked = select(
            FeedItem.id,
            func.row_number()
            .over(partition_by=FeedItem.feed_id, order_by=FeedItem.created_at.desc())
            .label("rank"),
        ).subquery()
        await db.execute(
            delete(FeedItem).where(
                FeedItem.id.in_(select(ranked.c.id).where(ranked.c.rank > MAX_ITEMS_PER_FEED))
            )
        )


def _interval(minutes: int) -> int:
    if not MIN_INTERVAL_MINUTES <= minutes <= MAX_INTERVAL_MINUTES:
        raise FeedError("invalid_interval")
    return minutes


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
