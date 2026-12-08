# JARVIS Phase 14 — Privacy & Security Report

**Module:** `ai_backend/multimodal/privacy.py` (`MediaPrivacyGuard`, `TempMediaManager`)

---

## 1. Verified Safeguards

- **Local-First & Zero Cloud Fallback:** All multimodal routes run on localhost loopback (`127.0.0.1:8000`), protected by the existing optional bearer token dependency (`require_auth`) and explicit localhost CORS allowlist (never wildcard `*`). Zero external AI API keys are required.
- **Explicit Permissions (Default Off):** `microphone`, `camera`, `screenshot`, and `wake_word` all default to `False`. `background_recording_allowed` is permanently `False`.
- **Visible Recording Indicators:** Active capture indicators (`CAM LIVE` in `LeftVisionHUD`, `● REC MIC/CAM` in `MultimodalTab`, and active waveform in `VoiceConsoleHUD`) only appear when authorized and running.
- **Strict Media Input Validation:**
  - Magic-byte signature checks for images (PNG, JPEG, WEBP, GIF, BMP) and audio (WAV, OGG, FLAC, MP3).
  - SVG, XML, HTML, and `<script>` payloads are explicitly rejected (`DISALLOWED_IMAGE_FORMAT`).
  - Upfront base64 size caps (`10 MB` images, `15 MB` audio) and decompression-bomb dimension caps (`4096×4096`, `16,777,216` max pixels).
- **Confined Temporary Storage & Automatic Cleanup:**
  - Ephemeral files are stored strictly inside `ai_backend/data/tmp_multimodal` with generated UUID filenames (no user filename path components) and trailing path-separator confinement checks.
  - Files are deleted automatically in `finally` blocks after transcription/analysis, via TTL expiration (`cleanup_expired`), via `POST /api/ai/multimodal/cleanup`, and on FastAPI shutdown lifespan.
- **Sensitive Document Protection:** `detect_sensitive_text()` scans OCR text for passwords, API keys, private key headers, SSN-like patterns, card-like digit sequences, and identity/bank keywords, redacts secret-like tokens via `redact_secrets()`, and sets `allow_auto_memory_save: False`.
- **Static Safety Scan:** Verified clean across all new and modified Phase 14 backend and frontend files (zero `shell=True`, `eval`, `exec`, wildcard CORS, or raw HTML injection).
