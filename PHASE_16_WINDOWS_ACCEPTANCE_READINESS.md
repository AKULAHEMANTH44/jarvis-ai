# PHASE 16 — WINDOWS ACCEPTANCE READINESS

## 1. Windows Architecture & Code Verification
- **Electron Desktop Host (`electron/main.cjs`, `electron/preload.cjs`)**:
  - `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, sender origin locked to `file:`, `http://localhost:3000`, and `http://127.0.0.1:3000`.
  - Allowlisted application launch (`ALLOWED_APPLICATIONS`) spawns with `shell: false`, blocks shell/script binaries (`cmd.exe`, `powershell.exe`, `pwsh.exe`, `rundll32.exe`, etc.), and filters dangerous CLI arguments.
  - Persistent permission policy stored in `app.getPath('userData')/jarvis-permissions.json` (`0o600`), with strict `validatePath` traversal/symlink checks and secret file blocking (`.env*`, `*.key`, `*.pem`, `*.kdbx`, etc.).
- **Python Windows Path & Control Agents (`ai_backend/devices/`)**:
  - `resolve_known_folders(DevicePlatform.WINDOWS)` resolves Windows Desktop/Documents/Downloads (preferring OneDrive redirected folders when present — verified via unit tests in `test_phase9_windows_audit.py`).
  - `BrowserControlAgent` validates `http://`/`https://` schemes and delegates via `os.startfile` on Windows rather than `cmd /c start`.
  - `DesktopControlAgent.propose_installation()` emits exact `winget install --exact` commands gated behind `ApprovalRequiredError`.

## 2. Audit Script Results (`ai_backend/scripts/windows_acceptance_audit.py`)
Executed on Linux container (`Python 3.11.2`):
- **20 Passed**: Boot without Gemini/Groq keys, 8 document format generators/verifiers, folder CRUD + rollback, duplicate detection + backup, Python project scaffold + `unittest`, React scaffold, app catalog discovery, install proposal & denial flow, task engine plan/pause/deny/approve/resume, and traversal/symlink/`.env`/token-replay/URL/loopback security checks.
- **5 Skipped (Requires Target Windows Host)**:
  1. Live FastAPI ASGI HTTP check (`fastapi`/`httpx` not installed in container).
  2. Live Windows Desktop folder create/rollback (`platform.system() != 'Windows'`).
  3. Live Windows OneDrive/Desktop existence check.
  4. Live Windows GUI application launch & `os.startfile` browser open.
  5. Interactive React + Electron desktop browser E2E check.

## 3. Target Host Runbook
To verify native Windows acceptance on an i7-1185G7 / 16 GB laptop:
1. Install Python deps: `pip install -r ai_backend/requirements.txt` and place a local `.gguf` model in `ai_backend/models/`.
2. Run `python ai_backend/scripts/windows_acceptance_audit.py` on Windows PowerShell.
3. Launch Electron (`npm run electron:dev`) alongside Python FastAPI (`uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000`) and run the interactive browser checklist.
