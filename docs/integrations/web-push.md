# Web Push (Phase 6.3)

SimAI can send its notifications to your browsers and installed PWAs through the
browser's own push service (Google FCM for Chrome/Edge/Android, Mozilla for Firefox,
Apple for Safari, Microsoft WNS). No account, key or third-party SDK is needed: each
SimAI server signs its messages with its own VAPID key (RFC 8292) and encrypts them for
each browser (RFC 8291).

## Turning it on

Open **Notifications → Notifications on this device → Turn on notifications**. The
browser asks for permission; SimAI then stores the subscription and lists the device.
"Send a test notification" checks the whole path. Each browser/device is turned on
separately and can be removed from the list.

- **iPhone / iPad:** Web Push works only for a web app added to the Home Screen
  (iOS/iPadOS 16.4+). Open SimAI in Safari → Share → *Add to Home Screen*, open it from
  there and turn notifications on. Needs HTTPS (core Phase 9).
- **Desktop Safari** (macOS 13+), Chrome, Edge and Firefox work in the browser.
- Browsers allow push only on HTTPS or `localhost`.

## What is sent

| Leaves your server | Never sent |
|---|---|
| notification id, title, in-app link (e.g. `/followups`) | notification body, mail text, memory, prompts, tool output |

The message is encrypted end to end for the browser; the push service sees only its
size and timing. The title is what you see on the lock screen, so notification titles
are kept short and generic. Clicking opens SimAI (same origin only) where the details
load after login.

## When it is sent

- New `normal` or `high` priority notifications. `low` priority stays in-app only.
- During quiet hours a push waits until they end (high priority is immediate, as
  in-app). A notification read or deleted before then is not pushed.
- Grouped notifications (same unread group) push once, not on every update.
- A push service answering 404/410 (browser unsubscribed) removes the device at once;
  10 failures in a row remove it too.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SIMAI_WEBPUSH_ENDPOINT_HOSTS` | FCM, Mozilla, `*.push.apple.com`, `*.notify.windows.com` | push services a subscription may point to; anything else is refused (SSRF) |
| `SIMAI_WEBPUSH_SUBJECT` | the public URL | VAPID contact (`mailto:` or `https:`) |
| `SIMAI_WEBPUSH_TTL_SECONDS` | 86400 | how long a push service keeps an undelivered message |
| `SIMAI_WEBPUSH_ALLOW_HTTP` | false | plain-http endpoints, for the E2E fake only; refused in prod |

The VAPID private key is generated on first use and kept only in the vault
(`webpush.vapid`, AES-256-GCM), so push needs `SIMAI_MASTER_KEY_FILE`. Rotating it
invalidates all subscriptions (turn push on again per device).

## Troubleshooting

"Test notification sent" but nothing appears: SimAI's part is done (the push service
accepted the message). Check, in order:

1. **macOS:** System Settings → Notifications → *Google Chrome* **and** *Google Chrome
   Helper (Alerts)*: allow notifications, style Banners or Alerts. Focus / Do Not Disturb
   off. Hidden notifications land in Notification Center.
2. **Browser:** in the page's DevTools console run
   `navigator.serviceWorker.ready.then(r => r.showNotification("Test"))`. If that shows
   nothing either, the operating system is hiding the browser's notifications.
3. **Network:** in Chrome, `chrome://gcm-internals` → Start Recording shows whether the
   message reached the browser. Networks that block Google's push connection (port
   5228) prevent delivery.

Manual check (2026-12-15): Chrome on macOS, real FCM, throwaway stack: subscription,
test push and display confirmed after enabling Chrome in macOS notification settings.

## Limits

- Delivery depends on the browser's push service and the device being online; there is
  no delivery receipt.
- Per-device preview levels and native mobile push (APNs/FCM apps) come with the
  Companion track (docs/companion/).
- Headless browsers cannot reach real push services: E2E uses a fake push service that
  verifies signatures and decrypts messages; a real browser was checked manually.
