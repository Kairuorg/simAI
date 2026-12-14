# RSS and Atom feeds (Phase 6.4)

SimAI can follow RSS 2.0, RSS 1.0 (RDF) and Atom feeds. New items are stored, shown on
the **Feeds** page, available to the assistant through the read-only `feeds_recent`
tool and can trigger automations (event `simai.feed.item`).

## Using it

1. **Feeds → Add a feed:** paste the feed address (https) and pick how often to check
   (15 minutes to once a day). SimAI fetches it once right away; a web page or a
   private address is refused with a reason.
2. Items already in the feed are recorded silently. Only items that appear later count
   as new.
3. **Title alerts:** per feed, add a keyword; a new item whose title contains it
   creates a notification (and a Web Push, if turned on). Matching ignores case and
   Turkish letters ("fiyat" matches "FİYAT"). An alert is an ordinary automation on the
   `simai.feed.item` event and also appears under Automations.
4. Automations can also start an agent run on new items. Such runs are **tainted**
   (source `rss` is third-party content): tools that need approval when tainted still
   ask, and the run's autonomy level limits the tools it gets.

## What is fetched and stored

| Stored per item | Not stored |
|---|---|
| title (300 chars), link (http/https only), date, plain-text summary (500 chars, HTML removed) | full article text, images, scripts, enclosures |

- Retention: items older than 30 days (by date) are deleted; each feed keeps at most
  500 items. Removing a feed deletes its items.
- Requests send no cookies and no credentials, only a generic `User-Agent`. Conditional
  GET (`ETag`, `Last-Modified`) avoids downloading unchanged feeds.

## Security (core/netguard.py, THREAT_MODEL T9)

Every request to an owner-chosen URL goes through the SSRF guard:

- https only (plain http only with `SIMAI_OUTBOUND_ALLOW_HTTP`, refused in prod); no
  credentials in the URL;
- the host is resolved once and **every** address must be globally routable: loopback,
  private, link-local (including cloud metadata 169.254.169.254), CGNAT, multicast and
  reserved ranges are refused, also when embedded in IPv6 (mapped, 6to4, Teredo, NAT64);
- the connection goes to the checked address (IP pinning; TLS SNI and the certificate
  check use the name), so DNS rebinding cannot switch the target;
- at most 3 redirects, each checked again; 2 MB after decompression; 10 s for the whole
  exchange; proxy variables from the environment are ignored;
- XML is parsed with `defusedxml` (no DTDs, no entities: XXE and "billion laughs" fail);
- links are kept only if they are absolute http(s); the web page opens them with
  `rel="noopener noreferrer"`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_OUTBOUND_ALLOW_HOSTS` | empty | host names exempt from the address check (e.g. an intranet feed). Each one is a deliberate SSRF exception. |
| `SIMAI_OUTBOUND_ALLOW_HTTP` | false | plain-http URLs; tests and E2E only, refused in prod |
| `SIMAI_FEEDS_MAX_PER_OWNER` | 50 | feed limit |

## Limits

- Polling happens in the worker; a failing feed backs off (interval × 2ⁿ, at most 24 h)
  and shows the reason on the Feeds page. HTTP 4xx/5xx, timeouts and parse errors count
  as failures.
- No feed autodiscovery from a web page address yet: paste the feed URL itself.
- Up to 50 new items are stored per check; a "new" item dated more than 7 days ago
  triggers no event.
