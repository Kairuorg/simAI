# Character animation and voice

Status: **Approved design (Companion Phase 0, 2026-12-15).** Facts checked on 2026-12-15; *unverified*
items are confirmed in the phase that needs them.

## 1. Animation technology

| | Licence | Authoring | Programmatic state | Web runtime | Idle cost | Same asset web / desktop / RN |
|---|---|---|---|---|---|---|
| **SVG + CSS / Web Animations** | our code | free, text files, diffable | full, in code | ~0 | ~0 (no loop when still) | geometry yes; RN animator is separate code |
| Rive | MIT runtime; **proprietary editor and `.riv` format** | free tier with limits; paid seats $9–120 / month | excellent (data binding) | 222–648 KB (brotli) | ~0 when settled | yes, one `.riv` |
| dotLottie | MIT | Lottie Creator: 5 free exports; After Effects paid | good (state machines) | WASM, size *unverified* | low | mostly |
| lottie-web | MIT | as above | basic (segments) | ~50–100 KB gz | medium (DOM) | yes |
| Native (SwiftUI / Compose) | — | code per platform | full | — | ~0 | no |
| Reanimated (RN) | MIT | code | full | — | ~0 | RN only |

**Decision proposed: SVG + a shared expression table.**
- The character is a small number of vector shapes. Its "animation" is a few parameters
  (eyes, indicator, tone, motion), as the concept page shows.
- The table `state → primitives` lives in `packages/companion-state`.
- Renderers:
  - web and Tauri: inline SVG + CSS/WAAPI;
  - React Native: `react-native-svg` + Reanimated;
  - widgets and Live Activities: pre-rendered still poses (PNG/SF Symbols-style
    vectors). Widgets cannot animate continuously anyway.
- Why not Rive first:
  - Contributors would depend on a proprietary editor and binary format, which is
    awkward for an open-source project.
  - The free tier may add a splash to exports (*unverified* for runtime files).
  - Rive stays an **optional later upgrade** (C9) if a designer wants richer motion.
    The state table already matches Rive's data-binding model.
- Reduce Motion:
  - `prefers-reduced-motion` and the OS settings map to the "still" level;
  - the owner can also choose full / reduced / off;
  - states are never dropped, only shown still.
- Performance rules:
  - no `requestAnimationFrame` loop;
  - CSS animations pause when the window is hidden;
  - idle after 30 s → static pose.

## 2. Voice

**Principles.**
- Push-to-talk first.
- No always-listening mic; wake word only later and only on explicit opt-in.
- A visible mic indicator while recording.
- Audio is not stored unless the owner opts in.
- The settings show which STT/TTS provider is used.
- Turkish and English.
- Voice is **input only**: a transcript goes through the same chat path, policy and
  approvals as typed text. A voice "yes" never approves a risky action; step-up
  ([devices-and-sync.md](devices-and-sync.md) §4) still applies.

### Speech-to-text (provider interface like the model gateway)

| Option | Turkish | Licence / cost | Use |
|---|---|---|---|
| **whisper.cpp on the server** (large-v3-turbo on Apple Silicon/GPU, small on CPU) + Silero VAD | large-v3 ≈ 6–8 % WER (FLEURS / Common Voice, independent re-score); turbo ≈ 10–12 % | MIT; $0 | **default** |
| Apple on-device (`DictationTranscriber`) | listed for Turkish by third parties | free | optional on Apple devices (*verify `supportedLocales` on device*) |
| Android on-device recognizer | Turkish pack *unverified* | free | optional |
| Deepgram Nova-3, ElevenLabs Scribe, Google Chirp 3, Azure | yes | usage-based, owner's own key | optional cloud |
| OpenAI `gpt-transcribe` | *unverified* | usage-based | optional; `whisper-1` / `gpt-4o-transcribe` shut down on 2027-02-26 |

### Text-to-speech

| Option | Turkish | Licence | Use |
|---|---|---|---|
| **OS voices** (`speechSynthesis`, AVSpeechSynthesizer, Android TTS) | yes (*voice names unverified*) | free, local | **default** |
| Piper (now `piper1-gpl`, GPL-3.0) | one voice, `tr_TR-dfki-medium`, dataset **CC BY-NC-SA** | non-commercial voice | optional server voice, licence warning shown |
| Azure Neural (tr-TR), ElevenLabs | yes | usage-based, owner's key | optional cloud |
| XTTS-v2 | yes | CPML non-commercial, vendor gone | **not used** |
| Kokoro | no Turkish | Apache-2.0 | — |

### Audio path

- The client records while the button is held (16 kHz mono).
- Audio is uploaded over HTTPS (chunked upload; streaming is decided in C6) to the
  server, which transcribes it and deletes the audio.
- Tauri: `getUserMedia` in WKWebView has known double or missing prompt issues
  (wry#1195). The C6 spike tests it, with a native Rust capture fallback.
- Microphone permission strings: `NSMicrophoneUsageDescription` and the audio-input
  entitlement on macOS; `RECORD_AUDIO` on Android, requested only when first used.

## 3. Tests (C6)

- A synthetic Turkish/English phrase set (recorded by the owner or synthetic TTS, never
  real third-party data); measured WER per provider.
- A test that audio is deleted after transcription.
- Mic indicator visible while recording (UI test).
- Denied permission → no recording possible.
- Voice "evet" on a risky approval → still requires step-up.
