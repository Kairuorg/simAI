"""RSS 2.0, RSS 1.0 (RDF) and Atom parsing on ``defusedxml`` (no DTDs, no entities).

The result is plain text only: titles and summaries have HTML stripped, links must be
absolute http(s) URLs, and every field is length-limited. Feed content is untrusted;
nothing here interprets it beyond extracting these fields.
"""

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as SafeET
from defusedxml import DefusedXmlException

TITLE_CHARS = 300
SUMMARY_CHARS = 500
LINK_CHARS = 2048
MAX_ITEMS = 200

ATOM = "{http://www.w3.org/2005/Atom}"
RSS1 = "{http://purl.org/rss/1.0/}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
DC = "{http://purl.org/dc/elements/1.1/}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
_SPACE = re.compile(r"\s+")


class FeedParseError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ParsedItem:
    guid: str
    title: str
    link: str | None
    published_at: datetime | None
    summary: str

    @property
    def guid_hash(self) -> str:
        return hashlib.sha256(self.guid.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ParsedFeed:
    title: str
    link: str | None
    items: list[ParsedItem]


class _TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in {"script", "style"}:
            self._skip += 1
        elif tag in {"br", "p", "div", "li"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def plain_text(value: str | None, limit: int) -> str:
    """HTML (or text) → one line of plain text, cut to ``limit`` characters."""
    if not value:
        return ""
    if "<" in value or "&" in value:
        parser = _TextOnly()
        parser.feed(value)
        parser.close()
        value = html.unescape("".join(parser.parts))
    text = _SPACE.sub(" ", value).strip()
    # Drop control characters (keeps the text safe to show and to log).
    text = "".join(ch for ch in text if ch.isprintable())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def safe_link(value: str | None, base: str | None = None) -> str | None:
    if not value:
        return None
    link = urljoin(base, value.strip()) if base else value.strip()
    try:
        parts = urlsplit(link)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc or len(link) > LINK_CHARS:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    return link


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _text(element: Element | None, path: str) -> str | None:
    if element is None:
        return None
    found = element.find(path)
    if found is None:
        return None
    return "".join(found.itertext())


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _item(
    guid: str | None, title: str | None, link: str | None, date: str | None, summary: str | None
) -> ParsedItem | None:
    clean_title = plain_text(title, TITLE_CHARS)
    key = (guid or "").strip() or link or clean_title
    if not key:
        return None
    return ParsedItem(
        guid=key[:LINK_CHARS],
        title=clean_title,
        link=link,
        published_at=_date(date),
        summary=plain_text(summary, SUMMARY_CHARS),
    )


def _rss2(channel: Element) -> ParsedFeed:
    base = safe_link(_text(channel, "link"))
    items: list[ParsedItem] = []
    for node in channel.findall("item")[:MAX_ITEMS]:
        link = safe_link(_text(node, "link"), base)
        item = _item(
            _text(node, "guid"),
            _text(node, "title"),
            link,
            _text(node, "pubDate") or _text(node, f"{DC}date"),
            _text(node, "description") or _text(node, f"{CONTENT}encoded"),
        )
        if item is not None:
            items.append(item)
    return ParsedFeed(plain_text(_text(channel, "title"), TITLE_CHARS), base, items)


def _rss1(root: Element) -> ParsedFeed:
    channel = root.find(f"{RSS1}channel")
    base = safe_link(_text(channel, f"{RSS1}link"))
    items: list[ParsedItem] = []
    for node in root.findall(f"{RSS1}item")[:MAX_ITEMS]:
        link = safe_link(_text(node, f"{RSS1}link"), base)
        item = _item(
            node.get(f"{RDF}about"),
            _text(node, f"{RSS1}title"),
            link,
            _text(node, f"{DC}date"),
            _text(node, f"{RSS1}description"),
        )
        if item is not None:
            items.append(item)
    return ParsedFeed(plain_text(_text(channel, f"{RSS1}title"), TITLE_CHARS), base, items)


def _atom_link(node: Element, base: str | None) -> str | None:
    fallback = None
    for link in node.findall(f"{ATOM}link"):
        rel = link.get("rel", "alternate")
        href = safe_link(link.get("href"), base)
        if rel == "alternate" and href:
            return href
        fallback = fallback or href
    return fallback


def _atom(root: Element) -> ParsedFeed:
    base = _atom_link(root, None)
    items: list[ParsedItem] = []
    for node in root.findall(f"{ATOM}entry")[:MAX_ITEMS]:
        item = _item(
            _text(node, f"{ATOM}id"),
            _text(node, f"{ATOM}title"),
            _atom_link(node, base),
            _text(node, f"{ATOM}published") or _text(node, f"{ATOM}updated"),
            _text(node, f"{ATOM}summary") or _text(node, f"{ATOM}content"),
        )
        if item is not None:
            items.append(item)
    return ParsedFeed(plain_text(_text(root, f"{ATOM}title"), TITLE_CHARS), base, items)


def parse_feed(data: bytes) -> ParsedFeed:
    """Parse a feed document. Raises ``FeedParseError`` for anything else."""
    try:
        root = SafeET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (SafeET.ParseError, DefusedXmlException, ValueError) as exc:
        raise FeedParseError("not a valid XML feed") from exc
    tag = _local(root.tag)
    if tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedParseError("RSS without a channel")
        return _rss2(channel)
    if root.tag == f"{RDF}RDF":
        return _rss1(root)
    if root.tag == f"{ATOM}feed":
        return _atom(root)
    raise FeedParseError("not an RSS or Atom feed")
