# ADR-0018: Companion client technology — Tauri 2, Expo, SVG character, local voice, push

Status: Accepted (2026-12-15, owner approved the Companion Phase 0 design)

## Context
The companion needs a desktop app (macOS first), mobile apps (iOS, Android), a
character animated on every platform, voice in Turkish and English, and push without a
third party reading content. Research on 2026-12-15 is summarised in
[desktop.md](../companion/desktop.md), [mobile.md](../companion/mobile.md) and
[animation-voice.md](../companion/animation-voice.md).

## Decision
1. **Desktop: Tauri 2 (≥ 2.13).**
   - Why: an empty app is about 5 MB to download (Electron about 268 MB) and uses less
     memory. Since 2.12.1, transparency no longer needs `macOSPrivateApi`. A Rust core
     handles SSE and the Keychain.
   - Plugins: `tauri-nspanel` for windows over full-screen apps and non-activating
     windows; cursor-polling hit tests for partial click-through.
   - The choice is final only after a one-week C2 spike with five checks. If the spike
     fails, the fallback is **Electron**, using the same UI packages.
2. **Mobile: React Native + Expo** (SDK 58 or the current stable at C4), with
   development builds and Continuous Native Generation; EAS is optional.
   - Native SwiftUI/Compose targets for widgets and Live Activities.
   - `expo-secure-store` and `expo-local-authentication`.
   - Flutter was rejected: no shared code with the existing TypeScript, and it brings no
     widget advantage.
3. **Character: SVG plus a shared state → primitives table.**
   - Renderers: CSS/WAAPI on web and desktop, `react-native-svg` + Reanimated on mobile,
     still poses in widgets.
   - Rive was rejected for now (proprietary editor and format) and kept as an optional
     later upgrade. Lottie was rejected: it is weaker at state-driven motion.
   - Reduce Motion is a first-class level.
4. **Voice.** Push-to-talk only.
   - STT default: whisper.cpp on the server plus Silero VAD (MIT, $0).
   - TTS default: the operating system's voices.
   - Optional cloud providers use the owner's own key. Piper's Turkish voice is
     non-commercial, and XTTS is excluded.
   - Audio is deleted after transcription. A voice "yes" never satisfies step-up.
5. **Push.**
   - Web Push (core 6.3) for the PWA.
   - The server talks directly to APNs (`.p8`) and FCM HTTP v1, using credentials the
     owner holds while the owner builds their own app.
   - Whether the project runs a relay that carries only wake-up or encrypted payloads
     (needed for a public store app) is decided before C9.
   - Expo's push service is not used.
6. **Distribution.**
   - Development builds only until the owner approves the Apple Developer Program
     ($99/year) and Google Play ($25).
   - No signing, notarisation, TestFlight or store submission without approval.

## Consequences
- WebKit risk on macOS (AIRI moved from Tauri to Electron) and on Linux, mitigated by
  the spike and framework-agnostic UI packages.
- Animation logic is written twice (CSS and Reanimated), but driven by one tested table.
- Windows and Linux come later (C8); WebKitGTK is the largest risk there.
- Platform limits are documented, not hidden: no screen-share detection on macOS, no
  background sockets on iOS, Android overlays stay opt-in.
