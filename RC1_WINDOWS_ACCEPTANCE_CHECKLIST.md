# JARVIS RC1 — WINDOWS ACCEPTANCE CHECKLIST

**Target Hardware Profile**: Windows 11 laptop, Intel Core i7-1185G7 (4C / 8T, AVX2/AVX-512), 16 GB RAM (CPU-only GGUF inference).

---

## 1. Pre-Flight Environment Setup (PowerShell)

- [ ] **Verify toolchain versions**
  ```powershell
  node -v     # Expect v18+ (v20+ recommended)
  npm -v
  python --version   # Expect 3.10 - 3.12
  ```
- [ ] **Install Node.js dependencies**
  ```powershell
  npm install
  ```
- [ ] **Create Python virtual environment & install backend dependencies**
  ```powershell
  python -m venv ai_backend\.venv
  .\ai_backend\.venv\Scripts\Activate.ps1
  pip install -r ai_backend\requirements.txt
  ```
  - If `llama-cpp-python` fails to build from source on Windows without C++ build tools, install the CPU wheel:
    ```powershell
    pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
    ```
  - *Alternative runtime*: Run a local `llama.cpp` `llama-server` on `http://127.0.0.1:8080` and set `$env:JARVIS_AI_RUNTIME="llama_server"`.
- [ ] **Optional Phase 14 local voice/vision binaries** (install only if testing local non-Web-Speech STT/TTS/OCR):
  - `pip install faster-whisper pyttsx3 pytesseract pillow`
  - Install Tesseract OCR binary (Windows PATH) and/or Piper TTS `.onnx` voice in `ai_backend\models\tts\`.
- [ ] **Confirm offline-first `.env` setup**
  - Copy `.env.example` to `.env` if custom overrides are desired.
  - Confirm `DEFAULT_LLM_MODE=LOCAL_ONLY` and `LOCAL_BRAIN_URL=http://127.0.0.1:8000`.
  - Confirm `GEMINI_API_KEY` and `GROQ_API_KEY` are blank/unset.
  - Note: `ai_backend\start_windows.bat` launches `uvicorn` directly; if you customize `ai_backend\.env`, load variables into PowerShell or pass `--env-file ai_backend\.env` to `uvicorn`.

---

## 2. Manual Local GGUF Model Placement & Missing-Model Check

- [ ] **Step 2A — Missing-model UX verification (before copying `.gguf`)**
  - Start Python backend with `ai_backend\models\` empty (except `.gitkeep` and `README.md`).
  - Confirm `GET http://127.0.0.1:8000/api/ai/status` reports `readiness: "model_missing"` (or `"runtime_missing"` if runtime absent) with `cloud_fallback_enabled: false`.
  - Confirm `POST http://127.0.0.1:8000/api/ai/chat` returns HTTP `503` (`MODEL_NOT_LOADED`) with setup instructions pointing to `ai_backend/models/`.
  - Confirm UI **LLM NEURAL BACKEND** shows `MODE: LOCAL_ONLY`, `Google Gemini: DISABLED`, `Groq: DISABLED`, and `LOCAL MODEL NOT FOUND` (no fake `READY` or Groq fallback).
- [ ] **Step 2B — Place verified local `.gguf` weights**
  - Manually place a recommended quantized model in `ai_backend\models\`:
    - Primary: `qwen2.5-3b-instruct-q4_k_m.gguf` (~2.0 GB disk, ~2.9 GB RAM at `n_ctx=4096`)
    - Coding alt: `qwen2.5-coder-3b-instruct-q4_k_m.gguf`
    - Low-RAM alt: `smollm2-1.7b-instruct-q4_k_m.gguf` (~1.1 GB disk)
  - Verify SHA-256 checksum against the upstream release before loading.

---

## 3. Startup Sequence (3 Terminals)

1. **Terminal 1 — Python Local AI Brain (`127.0.0.1:8000`)**
   ```powershell
   .\ai_backend\start_windows.bat
   # OR inside activated .venv:
   uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000
   ```
   - [ ] Confirm startup completes cleanly with zero `GEMINI_API_KEY` / `GROQ_API_KEY` warnings/errors.
2. **Terminal 2 — Node Express + React Frontend (`http://localhost:3000`)**
   ```powershell
   npm run dev
   ```
   - [ ] Open `http://localhost:3000` in Chrome or Edge.
3. **Terminal 3 — Optional Electron Desktop Wrapper**
   - Because `electron` is intentionally not bundled as a ~100 MB install in the sandbox `package.json`, install once on Windows before launching:
   ```powershell
   npm install -D electron
   npx electron electron/main.cjs
   ```
   - [ ] Confirm Electron window loads `http://localhost:3000` with `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`.

---

## 4. Automated Windows Host Verification

- [ ] **Run full Python test suite (with FastAPI/httpx installed)**:
  ```powershell
  .\ai_backend\.venv\Scripts\python.exe -m unittest discover -s ai_backend/tests -p "test_*.py" -v
  ```
  - [ ] Verify FastAPI HTTP route tests (`test_phase2_backend`, `test_phase16_integration`) are NO LONGER skipped and pass.
- [ ] **Run Windows Acceptance Audit script**:
  ```powershell
  .\ai_backend\.venv\Scripts\python.exe ai_backend\scripts\windows_acceptance_audit.py
  ```
  - [ ] Verify live Windows Desktop / OneDrive path checks and HTTP checks pass (expect 0 failures).
- [ ] **Run real local GGUF test** (with `.gguf` placed in `ai_backend\models\`):
  ```powershell
  .\ai_backend\.venv\Scripts\python.exe -m unittest ai_backend.tests.test_phase10_real_model -v
  ```
- [ ] **Run Frontend & Node checks**:
  ```powershell
  npm test
  npm run lint
  npm run build
  ```

---

## 5. Interactive Windows & Hardware Acceptance Checklist

- [ ] **Real Local GGUF Inference & Offline Airplane-Mode Proof**
  - Open **Command Center → Local AI Brain**, select `qwen2.5-3b-instruct-q4_k_m.gguf`, set `n_ctx=4096`, `n_threads=4`, click **Load Model**.
  - Disconnect laptop Wi-Fi / Ethernet.
  - Send multi-turn prompt via SSE streaming (`Local Chat`); verify live token streaming, `first_token_latency_ms`, `tokens_per_second` (expected ~8–14 tok/s on i7-1185G7), and cancellation (`Cancel` stops generation cleanly).
  - Verify **LLM Status Panel** displays `LOCAL MODEL READY`, exact loaded model filename, `LOCAL_ONLY`, and `DISABLED` for Gemini/Groq.
- [ ] **Holographic 3D HUD & Webcam Gesture Control**
  - Click **ENABLE CAM**, grant webcam access, confirm MediaPipe 21-landmark hand tracking renders smoothly alongside Three.js hologram without starving CPU/GPU.
  - Verify gestures: Open Palm, Fist standby, Pinch & Move, Two-Hand Zoom, Quick Swipe model switch, Push Shockwave, and instant track release on **DISABLE CAM**.
- [ ] **Voice & Multimodal Workflow**
  - Test microphone activation/deactivation, speech command execution, interruption/cancellation, image upload OCR/inspection, and screenshot preview.
- [ ] **Windows Filesystem, Documents & App Builder**
  - Approve a temporary Windows folder (`Desktop\JARVIS_RC1_Test` or OneDrive Desktop) via picker.
  - Create nested folders, generate & inspect PDF (5+ pages), DOCX, XLSX, PPTX, HTML, MD, CSV, TXT.
  - Generate Python Student Management app & run approval-gated `unittest`.
  - Test messy-folder `dry_run=true` organize preview -> approve -> execute -> rollback.
- [ ] **Electron Security & Permission Boundaries**
  - Launch an allowlisted app (`NOTEPAD` / `CALCULATOR` / `VS_CODE`), verify `shell: false`.
  - Confirm blocked binaries (`cmd.exe`, `powershell.exe`) and `.env`/`.key` secret reads return `BLOCKED` errors.
  - Confirm unapproved folder access and `..` traversal paths are rejected.
  - Toggle capability permissions in Desktop Permissions wizard and verify persistence across Electron restart (`%APPDATA%\...\jarvis-permissions.json`).
- [ ] **Diagnostics, Safe Backup & Recovery**
  - Trigger `/api/ai/system/diagnostics` and `/api/ai/system/backup/export` from Command Center; verify secrets are redacted.
  - Test `/api/ai/system/backup/restore` with `dry_run: true` and verify conflict prompt prevents silent overwrite.
- [ ] **Resource Stability Check (i7-1185G7 / 16 GB RAM)**
  - Keep Python backend + GGUF model + Electron/Browser HUD open simultaneously for 15+ minutes; confirm host free RAM stays above `1024 MB` guardrail (`JARVIS_MIN_FREE_RAM_MB=1024`) with no freeze/OOM.
