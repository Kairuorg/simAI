"""SSRF guard for owner-chosen URLs (core/netguard.py)."""

import gzip

import httpx2
import pytest

from simai.core.netguard import NetGuard, OutboundError, OutboundPolicy, address_allowed
from tests.support.feed_stub import PUBLIC_IP, FakeFeeds


@pytest.mark.parametrize(
    ("address", "allowed"),
    [
        ("93.184.215.14", True),
        ("2606:2800:21f:cb07:6820:80da:af6b:8b2c", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.10", False),
        ("169.254.169.254", False),  # cloud metadata
        ("100.64.0.1", False),  # carrier-grade NAT
        ("0.0.0.0", False),  # noqa: S104 - an address under test, not a bind
        ("224.0.0.1", False),  # multicast
        ("255.255.255.255", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),  # IPv4-mapped loopback
        ("::ffff:93.184.215.14", True),
        ("64:ff9b::a9fe:a9fe", False),  # NAT64 of 169.254.169.254
        ("2002:7f00:0001::", False),  # 6to4 of 127.0.0.1
        ("2001:0:4136:e378:8000:63bf:80ff:fffe", False),  # Teredo client 127.0.0.1
        ("fe80::1%eth0", False),
        ("not-an-ip", False),
    ],
)
def test_address_allowed(address: str, allowed: bool) -> None:
    assert address_allowed(address) is allowed


def _guard(fake: FakeFeeds, **policy: object) -> NetGuard:
    return NetGuard(
        OutboundPolicy(**policy),  # pyright: ignore[reportArgumentType]
        resolver=fake.resolve,
        transport=fake.transport(),
    )


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://news.example.test/feed", "scheme_not_allowed"),
        ("ftp://news.example.test/feed", "scheme_not_allowed"),
        ("file:///etc/passwd", "scheme_not_allowed"),
        ("https://user:pw@news.example.test/feed", "invalid_url"),
        ("https:///feed", "invalid_url"),
        ("https://news.example.test:99999/", "invalid_url"),
        ("https://" + "a" * 2100 + ".test/", "invalid_url"),
    ],
)
def test_url_syntax(url: str, code: str) -> None:
    with pytest.raises(OutboundError) as exc:
        _guard(FakeFeeds()).check_url(url)
    assert exc.value.code == code


async def test_connection_is_pinned_to_the_checked_address() -> None:
    fake = FakeFeeds()
    url = fake.feed("news.example.test", "/rss", "n")
    response = await _guard(fake).fetch("GET", url)
    assert response.status == 200 and b"<rss" in response.content
    [request] = fake.requests
    # Sent to the IP that was checked; the name stays in Host (and in TLS SNI).
    assert request["ip"] == PUBLIC_IP and request["host"] == "news.example.test"
    assert fake.lookups == ["news.example.test"]


@pytest.mark.parametrize(
    "addresses",
    [["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], [PUBLIC_IP, "192.168.0.1"], ["::1"]],
)
async def test_private_addresses_are_blocked(addresses: list[str]) -> None:
    fake = FakeFeeds()
    fake.feed("intranet.example.test", "/rss", "n")
    fake.host("intranet.example.test", *addresses)
    with pytest.raises(OutboundError) as exc:
        await _guard(fake).fetch("GET", "https://intranet.example.test/rss")
    assert exc.value.code == "blocked_address"
    assert fake.requests == []  # nothing was sent


async def test_ip_literals_are_checked_too() -> None:
    fake = FakeFeeds()
    for url in ("https://127.0.0.1/rss", "https://[::1]/rss", "https://169.254.169.254/latest"):
        with pytest.raises(OutboundError) as exc:
            await _guard(fake).fetch("GET", url)
        assert exc.value.code == "blocked_address"
    assert fake.lookups == [] and fake.requests == []


async def test_dns_rebinding_cannot_switch_the_address() -> None:
    """The name is resolved once per hop; the connection uses that answer."""
    fake = FakeFeeds()
    url = fake.feed("rebind.example.test", "/rss", "n")
    answers = iter([[PUBLIC_IP], ["127.0.0.1"]])

    async def rebinding(host: str, port: int) -> list[str]:
        fake.lookups.append(host)
        return next(answers)

    guard = NetGuard(OutboundPolicy(), resolver=rebinding, transport=fake.transport())
    await guard.fetch("GET", url)
    assert [r["ip"] for r in fake.requests] == [PUBLIC_IP]
    assert len(fake.lookups) == 1


async def test_redirects_are_checked_at_every_hop() -> None:
    fake = FakeFeeds()
    fake.host("public.example.test")
    fake.host("internal.example.test", "10.0.0.7")
    fake.route(
        "public.example.test",
        "/go",
        status=302,
        headers={"location": "https://internal.example.test/admin"},
    )
    with pytest.raises(OutboundError) as exc:
        await _guard(fake).fetch("GET", "https://public.example.test/go")
    assert exc.value.code == "blocked_address"
    assert [r["path"] for r in fake.requests] == ["/go"]
    # A redirect to plain http is refused too.
    fake.route("public.example.test", "/down", status=301, headers={"location": "http://x.test/"})
    with pytest.raises(OutboundError) as exc:
        await _guard(fake).fetch("GET", "https://public.example.test/down")
    assert exc.value.code == "scheme_not_allowed"


async def test_redirect_limit_and_relative_redirects() -> None:
    fake = FakeFeeds()
    url = fake.feed("hop.example.test", "/final", "n")
    for i in range(4):
        fake.route("hop.example.test", f"/r{i}", status=307, headers={"location": f"/r{i + 1}"})
    fake.route("hop.example.test", "/r4", status=308, headers={"location": "/final"})
    with pytest.raises(OutboundError) as exc:
        await _guard(fake).fetch("GET", "https://hop.example.test/r0")
    assert exc.value.code == "too_many_redirects"
    response = await _guard(fake).fetch("GET", "https://hop.example.test/r2")
    assert response.status == 200 and response.url == url


async def test_size_limit_applies_after_decompression() -> None:
    fake = FakeFeeds()
    fake.host("big.example.test")
    bomb = gzip.compress(b"<rss>" + b" " * 3_000_000)
    assert len(bomb) < 50_000
    fake.route("big.example.test", "/rss", body=bomb, headers={"content-encoding": "gzip"})
    with pytest.raises(OutboundError) as exc:
        await _guard(fake, max_bytes=1_000_000).fetch("GET", "https://big.example.test/rss")
    assert exc.value.code == "too_large"


async def test_content_type_and_allow_lists() -> None:
    fake = FakeFeeds()
    fake.host("web.example.test")
    fake.route("web.example.test", "/", body=b"<html></html>", content_type="text/html")
    with pytest.raises(OutboundError) as exc:
        await _guard(fake).fetch(
            "GET", "https://web.example.test/", accept_types=frozenset({"application/rss+xml"})
        )
    assert exc.value.code == "unexpected_content_type"
    # Operator-allowed host on a private address, over plain http (tests/E2E setting).
    fake.feed("feeds.lan", "/rss", "lan")
    fake.host("feeds.lan", "192.168.1.20")
    guard = _guard(fake, allow_hosts=frozenset({"feeds.lan"}), allow_http=True)
    response = await guard.fetch("GET", "http://feeds.lan/rss")
    assert response.status == 200
    assert fake.requests[-1]["ip"] == "192.168.1.20"


async def test_unknown_host_and_transport_errors() -> None:
    fake = FakeFeeds()
    with pytest.raises(OutboundError) as exc:
        await _guard(fake).fetch("GET", "https://nowhere.example.test/")
    assert exc.value.code == "dns_failed"

    def boom(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    fake.host("down.example.test")
    guard = NetGuard(OutboundPolicy(), resolver=fake.resolve, transport=httpx2.MockTransport(boom))
    with pytest.raises(OutboundError) as exc:
        await guard.fetch("GET", "https://down.example.test/")
    assert exc.value.code == "connect_failed"
