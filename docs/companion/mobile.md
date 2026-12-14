# Mobile Companion (iOS and Android)

Status: **Approved design (Companion Phase 0, 2026-12-15).** Facts checked against official docs on
2026-12-15. Items marked *unverified* must be confirmed before the phase that needs
them.

## 1. Recommendation: React Native + Expo (development builds)

| | React Native + Expo | Flutter |
|---|---|---|
| Language | TypeScript, the same as the web app | Dart |
| Shared code with web/desktop | types, protocol, `derive()`, API client, tokens | none (rewrite) |
| Widgets / Live Activities | still native (SwiftUI / Compose); `expo-widgets` helps | still native |
| Owner's existing experience | Caracal app (Expo SDK 57) | — |

Flutter offers nothing that removes native widget work, and it would split the
codebase. **Expo SDK 58** (RN 0.88, New Architecture only, built against the iOS 27 SDK)
is the target, or the latest stable SDK when Phase C4 starts. *Unverified:* the final
stable release of RN 0.88.

- **Expo Go is not enough.** Widgets, Live Activities, Face ID, push notifications
  (removed from Expo Go in SDK 53) and the Android overlay need a **development build**.
  We use Continuous Native Generation with config plugins; no manual edits under
  `ios/` or `android/` (they are regenerated).
- **EAS is optional.** `npx expo run:ios|android` or `prebuild` + Xcode/Gradle build
  locally without an Expo account. The EAS free tier (15 + 15 builds, slow queue) is
  enough for occasional cloud builds; paid tiers need owner approval.

## 2. Architecture

```
Mobile app (Expo, TypeScript)
  ├─ packages/companion-state, companion-protocol, api-client (shared)
  ├─ session: pairing + rotating tokens in expo-secure-store (Keychain / Keystore)
  ├─ foreground: SSE stream (same as desktop)   background: push only
  ├─ character: same skin as web (Rive or SVG → see animation-voice.md)
  └─ native targets: iOS widget + Live Activity (SwiftUI), Android widget (Glance),
     App Intents / quick actions, Android overlay service (opt-in)
                 │ HTTPS (REST + SSE in foreground) ─▶ SimAI server
                 ◀─ APNs / FCM (sent directly by the server, no Expo push relay)
```

**Background reality.** iOS suspends apps; there is no background SSE or WebSocket
(`beginBackgroundTask` gives about 30 s, with no guarantee). Android Doze suspends
the network as well. So the stream runs **only in the foreground**, and everything
that must reach a phone in the background is a push: high-priority APNs alert or FCM
notification message. On open, the app replays missed events from `Last-Event-ID`
([protocol.md](protocol.md)). Long tasks always run on the server.

## 3. Features and platform limits

### Home screen
Character + presence, a short daily summary, pending approvals, recent notifications,
active tasks, upcoming events/goals, quick chat, voice button (C6).

### iOS
| Feature | Limits that shape the design |
|---|---|
| Widgets (WidgetKit) | ~40–70 refreshes/day for a frequently viewed widget; entries ≥ ~5 min apart; **no continuous animation** (only ≤ 2 s transitions on data change). The widget shows a **still pose** of the character + text (state, count of approvals, next task). Interactive buttons (iOS 17+) only through App Intents (e.g. "Open approvals"). |
| Live Activities / Dynamic Island | max 8 h active + 4 h on the Lock Screen; payload ≤ 4 KB; custom animations ignored. Only for **long tasks the user started**, never for marketing or routine automations (App Review 4.5.3). Updated by APNs `liveactivity` pushes, priority 5 by default (budget-free); push-to-start needs iOS 17.2+. |
| App Intents / Shortcuts / Siri | "Ask SimAI", "Show approvals", "Start task" — each ends in the app or a server call; no approval of risky actions without unlocking + step-up. |
| Notification actions | "Open", "Snooze"; **"Approve" only for low-risk categories**; risky approvals open the app for step-up. |
| Share extension | send text/link/file to SimAI as a new task (C5). |
| Face ID / Touch ID | `expo-local-authentication` + a Secure Enclave key for server-verified step-up ([devices-and-sync.md](devices-and-sync.md) §4). |

### Android
| Feature | Limits that shape the design |
|---|---|
| Widgets (Glance) | `updatePeriodMillis` ≥ 30 min; otherwise update when the app is open or when an FCM message arrives. Still pose + text, like iOS. |
| Persistent notification / foreground service | Only while a user-started task is visible, and only with a declared foreground-service type and a Play Console declaration (Android 14+). `dataSync` max 6 h / 24 h (Android 15). Prefer plain notifications. |
| Floating overlay (`SYSTEM_ALERT_WINDOW`) | Android itself says "very few apps should use this permission". User grants it in system settings; **off by default**, one tap to remove, never combined with AccessibilityService. Play review friction is expected (*no official declaration page found; unverified*). It is a C5 opt-in, not core. |
| Biometrics / Keystore | BiometricPrompt Class 3 (`strong`) + Keystore key for step-up. |
| Doze / OEM battery killers | Do not ask for a battery-optimisation exemption (Google's own example says a chat app that can use FCM does not qualify). Rely on FCM. |

## 4. Notifications and push

**Who holds the push keys.** APNs and FCM credentials belong to whoever publishes the
app binary (bundle id / Firebase project). This is the key design question for a
self-hosted product:

| Option | Privacy | Burden | Use |
|---|---|---|---|
| A. Owner builds and signs their own app, with their own APNs `.p8` and Firebase project | full; the server sends directly to Apple/Google | high: developer accounts, builds | **C4 default** (the owner is the only user for now) |
| B. Project-run push relay (pattern used by Home Assistant, Matrix Sygnal, Nextcloud) carrying only "wake up, fetch item N" or an encrypted payload | the relay sees metadata only | the project runs a service | needed **before a public store app** (C9, owner decision) |
| C. Expo push service | Expo sees the payload | low | not used |
| D. UnifiedPush (Android, e.g. self-hosted ntfy) | full | the user installs a distributor | optional for Android (C9) |
| Web Push (core 6.3) | full; no developer account | none | works today for the PWA; on iPhone only when it is added to the Home Screen; payload ≤ 4 KB |

- The server talks directly to **APNs** (`.p8` token, ES256 JWT over HTTP/2, refreshed
  every 20–60 min) and **FCM HTTP v1** (service account → short-lived OAuth token).
- Credentials (`.p8`, Firebase service account) are kept in the vault, never in the app.
- An owner who refuses Google can turn Android push off; the app then updates only
  when it is opened.
- Payloads carry the id, a title (or a generic text) and a link, never a body.
  Sensitive categories are hidden on the lock screen by default.

## 5. Security on device

- Tokens in `expo-secure-store` (Keychain / Keystore-encrypted). Note: iOS Keychain
  items can survive a reinstall; the app clears them on first launch after reinstall.
- Local cache encrypted by OS data protection, minimal, wiped on revoke or sign-out.
- No API keys, model keys or integration tokens in the app bundle.
- Optional app lock (biometric) on open.
- Microphone permission is requested only on the first push-to-talk (C6).

## 6. Store policies that affect the design

- **Apple 4.2:** must be more than a wrapped website → native home, widgets and
  approvals.
- **Apple 5.1.2(i):** personal data shared with a "third-party AI" needs disclosure
  and explicit permission. SimAI's server may send data to Anthropic/OpenAI/Google
  models → the app shows which provider the owner's server uses and asks for consent
  before the first chat (local models need no such consent).
- **Apple 1.2 / 4.7 (chatbots):** reporting/contact information required; for a
  single-owner self-hosted assistant we document the self-hosted nature and provide
  contact + report links. Risk is reviewed before store submission (C9).
- **Apple 4.5.4:** the app must work without push → it does (in-app list).
- **Google Play:** foreground-service type declarations; overlay friction; personal
  developer accounts created after 2023-11-13 need **12 testers opted in for 14 days**
  in a closed test before production.

## 7. Accounts and costs (owner approval needed)

| Item | Cost | When |
|---|---|---|
| Apple Developer Program | $99 / year | APNs, TestFlight, Face ID on device builds beyond the free provisioning limits |
| Google Play Console | $25 once | internal / closed testing, store |
| Firebase project (FCM) | free | Android push |
| EAS (optional) | free tier; paid from $19 / month | only if cloud builds are wanted |

Development on the owner's own iPhone is possible with a free Apple ID (7-day
provisioning), but APNs and TestFlight require the paid program.

## 8. Tests

Unit tests for shared packages; component tests (React Native Testing Library);
end-to-end with Maestro on simulators/emulators; real-device runs on at least one
iPhone and one Android phone, reported per device. Push tested against a local fake
APNs/FCM server (under `tests/`) and once with real services in the manual check.
