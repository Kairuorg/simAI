# Companion phases, acceptance criteria and ordering

Status: **Approved design (Companion Phase 0, 2026-12-15).** Each phase ends with tests, a report with
technical risks, and the owner's approval before the next one starts. Phases are not
developed in parallel, except C1, which may run alongside the core roadmap.

## Ordering with the core roadmap

```
Core 6 (MVP-β, in progress: 6.3 Web Push, 6.4 RSS, 6.5 MCP)
  → C1 Web character            (needs: account event stream; uses 6.3 Web Push)
  → Core 7 Hardening & evaluation (TOTP/passkeys used by C3/C4 step-up)
  → C2 macOS Desktop Companion   (LAN / same Mac until Core 9; or private network)
  → C3 Cross-device sync         (full device registry, routing, revocation UI)
  → Core 8 Public repo prep, Core 9 Production deployment (HTTPS reachability)
  → C4 Mobile MVP → C5 Native mobile → C6 Voice → C7 Advanced desktop
  → C8 Windows & Linux → C9 Distribution & productisation
```

Two deviations from the section 48.29 order, both because of dependencies:
- **C2 includes the minimal device registry** (pairing, bearer tokens, rotation,
  revocation) from C3: a desktop app cannot sign in safely without it. C3 keeps the
  rest (routing, per-device prefs, UI, step-up).
- **C4 (mobile) after Core 9**: a phone outside the home network can only reach a
  self-hosted server that is deployed with HTTPS (or over a private network the owner
  sets up), and APNs/FCM need the owner's developer accounts.

## Phases

### C0 — Design and technical planning (this document set)
Deliverables: see [README.md](README.md) §"Phase 0 deliverables".
**Accept:** owner approves the character concept, the architecture (state machine,
protocol, devices), the technology choices and this ordering.

### C1 — Web character
Account-wide SSE stream + snapshot, `Presence` in the backend, `packages/companion-state`
and `companion-protocol`, the chosen skin in the web app (header + Today), speech
bubbles from real notifications, personality settings, reduced-motion support.
**Accept:** table-driven state tests pass; a failed run never shows `success`; stream
drop → `reconnecting`/`offline` → resume without lost events (E2E); approval pending →
`waiting_approval` in < 1 s; bubbles link to the right task/notification/approval;
quiet hours respected; idle CPU of the page measured and reported.

### C2 — macOS Desktop Companion
Phase 2 spike ([desktop.md](desktop.md) §8) → Tauri (or Electron) app: transparent
character, drag/snap/remember position, multi-monitor, always-on-top option, quick chat,
menu bar, native notifications, Keychain session, pairing + rotating tokens + revoke.
**Accept:** spike report; resource targets measured on a real Apple Silicon Mac; task
started on the Mac continues after the app quits (server-side), and the app shows the
result on restart; revoked device cannot call the API or keep its stream; character
hides on demand and (heuristically) over full-screen apps; no TCC prompt at install.

### C3 — Cross-device synchronisation
Devices page (rename, revoke, prefs, granted permissions), notification routing
(foreground wins, collapse keys, read sync), per-device preview levels, step-up
challenge for risky approvals (web: passkey from Core 7).
**Accept:** two simulated clients: approve on one → resolved on the other; one
notification → one delivery per device policy; revoked device → 401 and stream closed
within 15 s; sensitive notification has no preview on a `none` device.

### C4 — Mobile MVP (React Native + Expo development builds)
Home with character, chat, tasks, approvals (biometric step-up), notifications (APNs,
FCM), secure storage, tr/en, dark/light.
**Accept:** runs on a real iPhone and Android phone (reported per device, never
claimed otherwise); app killed by the OS → server task unaffected, push arrives; mic
permission denied → no recording possible; biometric step-up verified server-side.

### C5 — Native mobile integrations
iOS widgets (WidgetKit), Android widgets (Glance), Live Activities / Dynamic Island for
user-started long tasks only, Shortcuts / App Intents, share extensions, quick actions,
Android floating overlay (opt-in).
**Accept:** widgets within OS refresh budgets; Live Activity ends when the task ends;
overlay off by default and removable; store-policy checklist passed.

### C6 — Voice
STT/TTS adapters (local and cloud), push-to-talk, Turkish and English, voice
preferences, visible mic indicator, no audio stored without consent, provider shown.
**Accept:** Turkish/English test phrases transcribed within a measured WER on a
synthetic set; mic indicator always visible while open; audio not persisted by default
(test); provider disclosure in settings.

### C7 — Advanced desktop
Device Capability Registry, user-picked files/folders (security-scoped), local model
inference (Ollama/MLX), Shortcuts, user-approved automations.
**Accept:** device job only created when the device is online and has the permission;
offline device → job waits/cancels per policy; every local action goes through the
policy engine and approvals like any tool.

### C8 — Windows and Linux
Windows (WebView2) and Linux (WebKitGTK — highest risk) companions, tray,
notifications, installers.
**Accept:** platform test matrix run on real machines; known gaps documented.

### C9 — Distribution and productisation
Signed + notarized macOS builds, Windows signing, Linux AppImage, TestFlight / Play
internal testing → stores (each step owner-approved), secure updates, performance and
security audit, open-source release preparation.
**Accept:** update signature verified; store reviews passed; audit findings closed.

## Costs (estimates; nothing is bought without owner approval)

| Item | Cost | Needed from |
|---|---|---|
| Apple Developer Program (signing, notarization, TestFlight, APNs) | $99 / year | C2 for distribution (dev builds work without), C4 |
| Google Play Console | $25 once (+ 12 testers × 14 days closed test before production) | C4 internal testing / C9 |
| Firebase (FCM) | no charge for FCM itself | C4 |
| Code signing for Windows | certificate or cloud signing service, varies | C8 |
| Character design (optional) | freelance designer, owner's choice | before C9 |
| Cloud STT/TTS (optional) | usage-based; local defaults cost nothing | C6 |
| Development time | the largest cost: C1–C4 is several phases of work | — |
