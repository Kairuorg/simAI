# Personality, repository layout and integration with core SimAI

Status: **Approved design (Companion Phase 0, 2026-12-15).**

## 1. Customisable personality

Stored server-side in the assistant profile (already holds the agent name and model),
so every device has the same assistant.

| Setting | Values (initial) | Effect |
|---|---|---|
| Agent name | free text (SimAI is the platform name) | prompts, bubbles, notifications |
| Communication style | professional, research, technical peer, everyday, minimal | one short style block in the system prompt |
| Formality | formal (siz) / informal (sen) | Turkish address form |
| Response length | short / normal / detailed | style block + `max_tokens` hint |
| Humour | none / light | style block |
| Proactivity | existing autonomy levels (ADR-0014) | proactive engine, **code** |
| Voice | provider voice id, rate, volume, voice notifications on/off | voice adapters (Companion Phase 6) |
| Language | tr / en | UI + prompts |
| Greeting | on / off, time window | `greeting` state + morning bubble |
| Notification style | bubbles on/off, sounds, preview level per device | notify routing |
| Character | concept, colour, size, animation level, playfulness (calm / playful) | clients |

Rules:
- Personality is **text style only**. Policy, approvals, budgets, data-class routing and
  step-up stay in code (ToolExecutor, ADR-0009). No personality value is read by the
  policy engine, and the style block is assembled from fixed, validated options, never
  from free text the user or a tool supplied.
- Honesty: the assistant does not claim feelings or consciousness. Character
  expressions are labelled as status ("Onay bekliyor"), not emotions, in accessibility
  text and docs. A system-prompt line states this.
- Presets ("Profesyonel yönetici asistanı", "Araştırma asistanı", "Teknik çalışma
  arkadaşı", "Günlük yaşam asistanı", "Minimal ve sessiz") are just bundles of the
  settings above.

## 2. Repository layout

The spec suggests `apps/` + `packages/` including `agent-harness`, `memory`,
`proactive`, `security`. Those are **Python modules inside the modular monolith**
(ADR-0001) and stay there; splitting them into packages would break the import-linter
boundaries for no gain. Moving `backend/` and `web/` under `apps/` is a large
refactor (needs owner approval) with little benefit; proposal: keep them, add the new
parts beside them.

```
backend/                     # unchanged: api, worker, all Python modules
web/                         # unchanged: web app (PWA), gains the web character
desktop/                     # NEW (Companion Phase 2): Tauri 2 app (Rust shell + React UI)
mobile/                      # NEW (Companion Phase 4): Expo / React Native app
packages/                    # NEW: shared TypeScript, npm workspaces (no new tool)
  companion-state/           # derive(), state table, primitives — no dependencies
  companion-protocol/        # TS types generated from backend Pydantic (JSON Schema)
  api-client/                # typed fetch + SSE client (web, desktop; RN adapter)
  design-tokens/             # colours, radii, type scale → CSS vars + RN theme
  character-assets/          # skins: SVG sources (+ .riv/.lottie if chosen), licence file
docs/companion/              # this design set
```

What is shared and what is not:
- Shared: types, protocol, state logic, API client core, tokens, character assets.
- Not shared: screens and components. Web uses DOM + Tailwind; React Native uses
  native views. Desktop reuses the web React components inside its webview where that
  fits (chat panel), with its own small shell for the character window.

## 3. Integration plan with core SimAI

| Core change | Needed by | Notes |
|---|---|---|
| Account-wide event stream + `client_events` table + snapshot endpoint | C1 | builds on the existing run-event SSE and `LISTEN/NOTIFY` |
| `Presence` computation (Python) | C1 | reads harness/approvals/workflows/notify through their service interfaces (import-linter) |
| Tool `activity` tag (`reading`, `writing`, `researching`) | C1 | declarative, on the tool spec; default `working` |
| Personality settings in the profile | C1 | style block; tests that policy is unaffected |
| Task pause/resume (harness) | C1/C3 | the harness already checkpoints; pause = stop at the next checkpoint |
| `devices` table, pairing, bearer tokens, rotation, revocation | C2 (minimal), C3 (full) | the desktop app cannot sign in safely without it |
| Step-up challenge for approvals | C4 | device keys + biometrics |
| Push providers: Web Push (core Phase 6.3), APNs, FCM | 6.3, C4 | one `notify` delivery interface, per-device routing |
| Voice adapters (STT/TTS) | C6 | provider-independent interface like the model gateway |
| Device Capability Registry + device jobs | C7 | server queues a job only for an online device with the permission |

**Reachability.** Desktop and mobile clients outside the home network can reach the
self-hosted server only after production deployment (core Phase 9: HTTPS) or through a
private network such as Tailscale/WireGuard. Until then the desktop companion works on
the same Mac/LAN. Never expose the Mac or phone to the internet; devices make
outbound, authenticated connections only.

## 4. Character assets and licences

- The four concepts are original work made for SimAI. Concept D is a stylised character,
  not a portrait of any real person (plain SVG, no third-party
  shapes, fonts or emoji). The chosen skin becomes `packages/character-assets` with its
  source files.
- Asset licence is part of the open-source licence decision (core Phase 8, owner): a
  common pattern is code under the project licence and the character under CC BY 4.0
  (reusable with attribution) or a trademark-style restriction on the name and mascot.
  No decision is taken here.
- No third-party brand, emoji set, mascot or animation is copied. If Rive or Lottie is
  chosen, runtime licences and the editor's terms are recorded in the asset folder.
