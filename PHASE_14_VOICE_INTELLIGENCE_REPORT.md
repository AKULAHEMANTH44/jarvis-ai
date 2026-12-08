# JARVIS Phase 14 — Voice Intelligence Report

**Backend Module:** `ai_backend/multimodal/voice_engine.py` (`LocalVoiceEngine`)  
**Frontend Integration:** `src/services/speechService.ts` (preserved), `src/components/HUD/VoiceConsoleHUD.tsx`, `src/components/CommandCenter/MultimodalTab.tsx`

---

## 1. Implemented Capabilities

- **Lifecycle State Machine:** Tracks `IDLE`, `LISTENING`, `PROCESSING`, `SPEAKING`, `CANCELLED`, and `ERROR` states synchronized between backend status responses and HUD indicators.
- **Explicit Microphone Permission:** `transcribe()` enforces `privacy.require_permission("microphone", ...)` by default and returns `MICROPHONE_PERMISSION_REQUIRED` (`ok: False`, `cloud_fallback_used: False`) when denied.
- **Noise Handling (Pure Python):** `analyze_wav_pcm_energy()` inspects 16-bit PCM WAV buffers using RMS energy subsampling to catch silent/near-silent captures before invoking STT.
- **Wake-Word Support (Explicit Opt-In):** Disabled by default (`wake_word` permission = `False`). When explicitly enabled by the user, `detect_wake_word()` matches and strips the configured wake-word case-insensitively (`re.IGNORECASE`) to isolate the command.
- **Pluggable Offline STT:** Supports `faster-whisper` / `whisper.cpp` local weights in `ai_backend/models/stt/`. When no local STT runtime is installed, honestly returns `STT_MODEL_UNAVAILABLE` with zero cloud fallback.
- **Natural TTS & Streaming Speech:** `synthesize()` and `stream_speech_chunks()` support local TTS backends (`piper` / `pyttsx3`) and split responses at natural sentence boundaries (`max_chunk_chars=180`).
- **Interruption & Cancellation:** `interrupt()` increments the voice epoch, cancels active `CancellationToken` jobs, clears the microphone recording indicator, and returns the engine immediately to `IDLE`.

---

## 2. Current Sandbox Limitations

- Neither `faster-whisper`, `whisper.cpp`, `piper`, nor `pyttsx3` is installed in this sandbox environment.
- Real audio-model transcription and synthesis accuracy require manual local installation of a user-approved model (no automatic downloads are performed).
