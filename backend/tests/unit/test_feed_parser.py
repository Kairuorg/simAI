"""RSS/Atom parsing on defusedxml: formats, plain-text output, hostile documents."""

from datetime import UTC, datetime

import pytest

from simai.feeds.parser import FeedParseError, parse_feed, plain_text

RSS2 = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Ornek &amp; Kaynak</title><link>https://news.example.test/</link>
<item><guid>a-1</guid><title>Ilk &lt;b&gt;haber&lt;/b&gt;</title><link>/haber/1</link>
<pubDate>Tue, 15 Dec 2026 08:00:00 +0300</pubDate>
<description>&lt;p&gt;Merhaba&lt;script&gt;alert(1)&lt;/script&gt;
 d&amp;uuml;nya&lt;/p&gt;</description></item>
<item><title>Linksiz</title><link>javascript:alert(1)</link></item>
<item><description>no title, no guid, no link</description></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title type="text">Atom ornek</title>
<link href="https://blog.example.test/"/>
<entry><id>tag:blog.example.test,2026:1</id><title>Atom girdisi</title>
<link rel="self" href="https://blog.example.test/self"/>
<link rel="alternate" href="https://blog.example.test/1"/>
<updated>2026-12-14T10:00:00Z</updated><summary>Kisa ozet</summary></entry>
</feed>"""

RSS1 = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel rdf:about="https://old.example.test/"><title>RDF ornek</title>
<link>https://old.example.test/</link></channel>
<item rdf:about="https://old.example.test/1"><title>RDF girdisi</title>
<link>https://old.example.test/1</link><dc:date>2026-12-13T09:00:00+00:00</dc:date></item>
</rdf:RDF>"""


def test_rss2() -> None:
    feed = parse_feed(RSS2)
    assert feed.title == "Ornek & Kaynak" and feed.link == "https://news.example.test/"
    first, second = feed.items  # the item with nothing to identify it is dropped
    assert first.title == "Ilk haber"
    assert first.link == "https://news.example.test/haber/1"  # relative → absolute
    assert first.published_at == datetime(2026, 12, 15, 5, 0, tzinfo=UTC)
    assert first.summary == "Merhaba dünya"  # tags and scripts removed
    assert second.link is None  # javascript: links are dropped
    assert second.guid == "Linksiz" and len(first.guid_hash) == 64


def test_atom_and_rss1() -> None:
    atom = parse_feed(ATOM)
    assert atom.title == "Atom ornek"
    [entry] = atom.items
    assert entry.link == "https://blog.example.test/1"  # rel=alternate wins
    assert entry.guid == "tag:blog.example.test,2026:1"
    assert entry.published_at == datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    rdf = parse_feed(RSS1)
    assert rdf.title == "RDF ornek"
    [item] = rdf.items
    assert item.guid == "https://old.example.test/1" and item.title == "RDF girdisi"


@pytest.mark.parametrize(
    "document",
    [
        # Billion laughs (entity expansion).
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
        b"<rss><channel><title>&lol2;</title></channel></rss>",
        # External entity (XXE).
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b"<rss><channel><title>&x;</title></channel></rss>",
        # Any DTD at all.
        b'<?xml version="1.0"?><!DOCTYPE rss SYSTEM "http://evil.example/x.dtd"><rss/>',
        b"<html><body>not a feed</body></html>",
        b"<rss version='2.0'></rss>",
        b"not xml at all",
        b"",
    ],
)
def test_hostile_or_invalid_documents_are_refused(document: bytes) -> None:
    with pytest.raises(FeedParseError):
        parse_feed(document)


def test_plain_text_limits_and_control_characters() -> None:
    assert plain_text("a\x00b\u202ec  d\n\te", 100) == "abc d e"
    long = plain_text("x" * 1000, 500)
    assert len(long) == 500 and long.endswith("…")
    assert plain_text(None, 10) == ""
