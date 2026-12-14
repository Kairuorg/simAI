# Desktop Companion (macOS first)

Status: **Approved design (Companion Phase 0, 2026-12-15).** Facts below were checked against official
docs and issue trackers on 2026-12-15 (sources inline). Items marked *unverified* must
be proven in the Phase 2 spike before we rely on them.

## 1. Recommendation: Tauri 2, with an Electron fallback kept open

| | Tauri 2 (2.13.1, Dec 2026) | Electron (~v45) |
|---|---|---|
| Empty-app bundle (macOS arm64) | ≈ 5 MB | ≈ 268 MB |
| Process-tree RAM, empty app | ≈ 97 MB | ≈ 368 MB |
| Startup, empty app | ≈ 1.4 s | ≈ 0.25 s |
| Rendering engine | system WKWebView (follows macOS version) | bundled Chromium (pinned) |
| Transparent frameless window | yes; `macOSPrivateApi` **no longer needed since 2.12.1** | yes |
| Over full-screen apps / all Spaces | inconsistent with plain APIs; reliable via **NSPanel** (`tauri-nspanel`, community, Apache-2.0) | built in (`visibleOnFullScreen`, window levels) |
| Click-through | whole window only; per-area needs cursor polling | whole window + forwarded mouse moves |
| Security model | capabilities per window; Rust core | contextIsolation + sandbox + fuses |
| Updater | official plugin, signatures mandatory | electron-updater / Squirrel.Mac |

Sizes are from a CI benchmark of empty apps (Elanis, *web-to-desktop-framework-
comparison*, updated 12/2026); WKWebView runs in separate WebKit processes, so we will
re-measure the real companion ourselves (Activity Monitor, §6).

Why Tauri: ~50× smaller download, lower memory, a Rust core for the SSE connection and
Keychain, and the transparency blocker is gone. Main risk: WebKit quirks. AIRI
(an open-source AI companion, ~52k stars) moved its desktop app from Tauri to Electron
after months of WebKit/Web Audio/Linux WebGL problems (moeru-ai/airi#520). Mitigation:
keep the character renderer and UI framework-agnostic (plain React + SVG), prototype
the risky window behaviours in week 1 of Phase 2, and switch to Electron if the spike
fails. The decision is final only after that spike.

## 2. Architecture

```
┌──────────────── Tauri app (one process + WebKit helpers) ────────────────┐
│ Rust core                                                                 │
│  - session: pairing, refresh rotation, tokens in macOS Keychain (keyring)│
│  - stream: one SSE connection, Last-Event-ID, backoff, presence cache     │
│  - native: tray/menu bar, notifications, autostart, global shortcut,      │
│    window state, NSPanel, full-screen heuristic, updater                  │
│ Windows (webviews, same React UI package)                                 │
│  - character: transparent, frameless, non-activating panel, ~160×180 px   │
│  - quick chat: small popover anchored to the character or the menu bar    │
│  - (dashboard opens the web app in the default browser or a big window)   │
└───────────────────────────────────────────────────────────────────────────┘
          │ HTTPS (REST + SSE), bearer token; outbound only
          ▼
      SimAI server (api) — the only place where the agent runs
```

- The webviews never see tokens: the Rust core performs requests and exposes narrow
  commands (`send_message`, `decide_approval`, …) through Tauri capabilities granted only
  to the window that needs them. No remote origin gets IPC.
- The character window renders `derive()` from `packages/companion-state`; it has no
  business logic.

## 3. Features and how

| Feature | Approach | Risk |
|---|---|---|
| Transparent, frameless window | `transparent: true, decorations: false, shadow: false` | white background in bundled DMG builds reported (tauri#13415) → test release builds early |
| Drag to move, snap to corners, remember position, multi-monitor | `startDragging`, monitor APIs, `window-state` plugin; snap computed per monitor work area | low |
| Always-on-top (optional) | `set_always_on_top`; NSPanel level for over-full-screen | medium (needs `tauri-nspanel`) |
| Show over full-screen apps / all Spaces | NSPanel with `canJoinAllSpaces` + `fullScreenAuxiliary` | medium |
| Click-through around the character | toggle `set_ignore_cursor_events` from a hit-test (cursor polling at low rate, only when the cursor is near) | lag; CPU of polling must be measured |
| Do not steal focus | `focus: false`, accessory activation policy, non-activating panel | low |
| Hide / show, size, appearance | tray menu + global shortcut + settings | low |
| Launch at login | `autostart` plugin (LaunchAgent) | low |
| Menu bar / tray | built-in tray API + `positioner` for the popover | low |
| Native notifications | `notification` plugin; routing decided by the server | low |
| Keyboard shortcuts | `global-shortcut` plugin; avoid Option+Shift combos (broken on Sequoia) | low; *Accessibility permission not expected (unverified)* |
| Speech bubbles | inside the character window; queued, merged, quiet hours from the server | low |
| Do not disturb | local toggle + server quiet hours; macOS Focus state is not exposed to apps reliably → manual toggle first | — |
| Auto-hide during full-screen, presentations, screen sharing, calls | **no public API** to detect screen sharing (Apple DTS); full-screen only by heuristics (window bounds; AX needs Accessibility). Offer: "hide when any app is full screen" (heuristic), a hotkey, and a "presenting" toggle. We do not promise automatic detection of screen sharing. | high (platform limit) |
| Hide from screen capture | **not possible reliably** on macOS 15+ (`NSWindowSharingNone` ignored by ScreenCaptureKit) | platform limit, documented |
| Auto-update | `updater` plugin, signed artifacts (`.app.tar.gz` + `.sig`), static JSON feed on GitHub Releases | requires signing (§5) |

## 4. Permissions

A transparent, always-on-top, click-through window needs **no** TCC permission.
Defaults: everything off.

| Permission | When asked | Notes |
|---|---|---|
| Notifications | first time the owner enables desktop notifications | one prompt |
| Microphone | first push-to-talk (Companion Phase 6) | `NSMicrophoneUsageDescription` + audio-input entitlement under hardened runtime |
| Screen Recording | **never** in the plan | would be needed for window titles; Sequoia re-prompts monthly |
| Accessibility | only if the owner opts into precise full-screen detection | explain why first |
| Full Disk Access | never | local files via the file picker (security-scoped) in Phase 7 |

## 5. Distribution

- **Signing and notarization** need the Apple Developer Program (**$99/year**, owner
  approval required) and a Developer ID Application certificate; notarization requires
  the hardened runtime. Since macOS 15 an unsigned app can only be opened through
  System Settings → Privacy & Security → Open Anyway, so unsigned builds are for
  development only.
- Channels: GitHub Releases (DMG + updater feed), later a Homebrew cask in our own tap
  (Homebrew now refuses unsigned casks).
- Mac App Store: not planned. Whether a Tauri transparent window passes review is
  *unverified*.
- Until the owner approves the developer account: local development builds only.

## 6. Resource targets (to be measured, not claimed)

| Metric | Target | How measured |
|---|---|---|
| Idle CPU (character still, stream open) | < 0.5 % of one core | Activity Monitor / `powermetrics`, 10 min |
| Active CPU (animating) | < 5 % | same, during `working` |
| Memory (all processes incl. WebKit) | < 150 MB | Activity Monitor process tree |
| Startup to visible character | < 2 s | timestamped log |
| Notification latency (server event → bubble) | < 1 s on LAN | event timestamps |
| Reconnection after network loss | < 5 s after network returns | scripted test |
| Frame rate while animating | 30–60 fps; 0 when idle | Web Inspector timeline |

WKWebView caps `requestAnimationFrame` at 60 fps on macOS 13–15. The renderer pauses
completely in idle (after 30 s), sleeping, offline and hidden states.

## 7. Prior art

BongoCat (Tauri, Apache-2.0), WindowPet (Tauri + React, MIT), AIRI (MIT; Tauri →
Electron), Open-LLM-VTuber (Electron pet mode). We reuse ideas, not code or assets.

## 8. Phase 2 spike (week 1, before committing to Tauri)

1. Release-built transparent window on Apple Silicon (macOS 15 and 26).
2. NSPanel over a full-screen app and across Spaces.
3. Click-through with hit-test polling; measure CPU.
4. SSE in the Rust core with reconnect; token in Keychain.
5. Character animation CPU in WKWebView (idle and active).
Pass all five → Tauri. Fail 1–3 → Electron with the same UI packages.
