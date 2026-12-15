# SimAI Companion — Phase 0 design set

Status: **Approved by the owner on 2026-12-15** (C0 design). C1 (web character) is
implemented: see [c1-report.md](c1-report.md) and ADR-0019. Later phases need the
owner's approval (see [phases.md](phases.md)).

SimAI Companion is the face of the one SimAI agent on the web, desktop and mobile. The
server is the brain: it runs every task, holds all memory and decides all permissions.
Clients show its real state, start tasks, collect approvals and deliver notifications.
They never run a second agent.

## Phase 0 deliverables (section 48.31)

| # | Deliverable | Where |
|---|---|---|
| 1 | Character design concepts (4, original) + app icon preview | [concepts/index.html](concepts/index.html) — open in a browser |
| 2 | Desktop Companion architecture | [desktop.md](desktop.md) |
| 3 | Mobile Companion architecture | [mobile.md](mobile.md) |
| 4 | Cross-platform feature matrix | §1 below |
| 5 | Animation technology comparison | [animation-voice.md](animation-voice.md) §1 |
| 6 | Companion State Machine | [state-machine.md](state-machine.md) |
| 7 | Shared event protocol | [protocol.md](protocol.md) |
| 8 | Device registration and authorisation | [devices-and-sync.md](devices-and-sync.md) §2–5 |
| 9 | Cross-device synchronisation | [devices-and-sync.md](devices-and-sync.md) §6, §8 |
| 10 | Push notification architecture | [devices-and-sync.md](devices-and-sync.md) §7, [mobile.md](mobile.md) §4 |
| 11 | Voice architecture | [animation-voice.md](animation-voice.md) §2 |
| 12 | Native widget strategy | [mobile.md](mobile.md) §3 |
| 13 | iOS and Android OS constraints | [mobile.md](mobile.md) §2–3, §6 |
| 14 | Desktop resource targets | [desktop.md](desktop.md) §6 |
| 15 | Mobile battery targets | §3 below |
| 16 | Distribution and signing requirements | [desktop.md](desktop.md) §5, [mobile.md](mobile.md) §6–7 |
| 17 | Companion development costs | [phases.md](phases.md) "Costs" |
| 18 | Acceptance criteria per phase | [phases.md](phases.md) |
| 19 | Open-source character assets and licence strategy | [personality-repo-integration.md](personality-repo-integration.md) §4 |
| 20 | Integration plan with core SimAI | [personality-repo-integration.md](personality-repo-integration.md) §3 |

Also: personality settings and the repository layout
([personality-repo-integration.md](personality-repo-integration.md) §1–2). Accepted ADRs:
[0017](../adr/0017-companion-architecture.md) (architecture, protocol, devices) and
[0018](../adr/0018-companion-client-technology.md) (desktop, mobile, animation, voice,
push).

## 1. Feature matrix

Legend: ✅ planned · ◐ limited by the platform · — not planned · (Cn) = companion phase

| Feature | Web (PWA) | macOS | iOS | Android | Windows/Linux |
|---|---|---|---|---|---|
| Character with live state | ✅ C1 | ✅ C2 | ✅ C4 | ✅ C4 | ✅ C8 |
| Character outside the app window | — | ✅ transparent panel C2 | — | ◐ overlay, opt-in C5 | ◐ C8 (Linux WebKitGTK risk) |
| Chat, tasks, approvals | ✅ | ✅ quick chat + web | ✅ | ✅ | ✅ |
| Risky approval with step-up | passkey (Core 7) | Touch ID + device key | Face ID + Secure Enclave | BiometricPrompt + Keystore | Windows Hello C8 |
| Real-time stream (foreground) | SSE | SSE (Rust core) | SSE | SSE | SSE |
| Background notifications | Web Push (6.3) | native notification | APNs ◐ | FCM | native |
| Lock-screen / widget | — | menu bar | widget + Live Activity ◐ C5 | Glance widget ◐ C5 | tray |
| Shortcuts / intents | — | global hotkey, Shortcuts C7 | App Intents C5 | quick actions C5 | hotkey |
| Voice (push-to-talk) | ✅ C6 | ✅ C6 | ✅ C6 | ✅ C6 | C8 |
| Local files (user-picked) | upload | security-scoped picker C7 | share extension C5 | share target C5 | picker C8 |
| Hide during full-screen / screen share | — | ◐ heuristic + hotkey | — | — | ◐ |
| Offline view (cached, read-only) | ◐ | ✅ | ✅ | ✅ | ✅ |

## 2. Device Capability Registry

Clients declare capabilities and report granted OS permissions
([devices-and-sync.md](devices-and-sync.md) §2). The server uses them for exactly two
things:
1. **Routing**, e.g. pushing only to devices that can receive push.
2. **Device jobs (C7)**: the server queues a local action, such as "open this file" or
   "run this Shortcut", only for a device that is online, owns the capability and has
   the OS permission.

Device jobs are tools like any other: the policy engine decides, approvals apply,
the audit log records them, and the client executes only the declared job type with
validated parameters. A device can never call another device. No device job exists
before C7.

## 3. Mobile battery targets (measured on real devices, not claimed)

| Situation | Target | How measured |
|---|---|---|
| App in background | ~0 % attributable (no background sockets, no polling) | iOS Battery settings / Xcode Energy Log; Android Battery Historian |
| App open, idle character | < 2 % battery per hour on a mid-range phone | 30-min screen-on run, same brightness |
| Animating (task running) | < 4 % per hour | same |
| Push handling | no wake-ups without a user-visible notification (APNs alert / FCM notification); Live Activity updates at priority 5 by default | push logs |
| Widget refresh | inside OS budgets (iOS ~40–70/day; Android ≥ 30 min or on push) | widget timeline logs |

## 4. Decisions for the owner

1. ~~Character concept~~ **Decided (owner, 2026-12-15): concept D (Sim)**, with two
   buns, brown hair and wheat skin as the default look. Hair style, hair colour and skin
   tone stay user-selectable, and the bow and hair ties carry the status colour.
   Playful expressions are the default; calm is a setting.
2. Desktop technology: Tauri 2 after a one-week spike, with Electron as the fallback.
3. Mobile technology: React Native + Expo development builds.
4. Animation: SVG plus a shared state table (Rive optional later).
5. Real-time: one account-wide SSE stream plus push. No WebSocket until voice.
6. Device auth: pairing code, opaque rotating tokens and server-verified biometric
   step-up.
7. Repository: keep `backend/` and `web/`; add `desktop/`, `mobile/` and `packages/`.
   No move to `apps/`.
8. Order: finish core Phase 6, then C1 (web character), then Core 7, then C2 (macOS).
   Mobile comes after Core 9 (HTTPS deployment).
9. Mobile push keys: the owner's own developer accounts first. Whether the project runs
   a relay is decided before any store release.
10. Paid items are approved one by one: Apple $99/year, Google Play $25.

## 5. Known limits (platform facts, not shortcuts)

- macOS offers no public API that reliably detects screen sharing or hides a window from
  screen capture.
- iOS gives no background sockets, and widgets cannot animate continuously.
- Android overlays draw store-review friction and stay opt-in.
- Clients outside the home network need the server deployed with HTTPS (Core 9) or a
  private network.
- The only official Turkish Piper voice is non-commercial, so the default text-to-speech
  is the operating system's own voice.
