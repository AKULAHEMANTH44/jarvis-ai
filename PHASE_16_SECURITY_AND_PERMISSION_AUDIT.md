# PHASE 16 — SECURITY AND PERMISSION AUDIT

## 1. Security Controls Verified & Hardened
1. **Target-Bound Single-Use Approval Tokens** (`ai_backend/devices/permission_manager.py`):
   - `require_or_consume_approval` now normalizes and verifies exact target equality (`_normalize_target(req.target) == _normalize_target(target)`) in addition to action match, expiry, single-use consumption, and bounds (`max_requests=500`, `cleanup_expired_requests()`).
   - **Verified PoC**: Using a valid `FILE_DELETE` token minted for `a.txt` against `b.txt` raises `PermissionDeniedError` and logs `"Approval target mismatch"`.
2. **Path Traversal, Symlink Escape & Secret Exclusion** (`ai_backend/devices/permission_manager.py`, `electron/main.cjs`):
   - `resolve_and_check_path` blocks `..` traversal, unresolved parent exits, and symlinks pointing outside approved roots (`PathViolationError`).
   - Secret patterns (`.env*`, `*.key`, `*.pem`, `*.kdbx`, `secrets*.json`, etc.) are blocked across Python filesystem/backup agents and Electron IPC (`SECRET_FILE_BLOCKED`).
3. **Ecosystem Authentication, Replay & Master Secret Hardening** (`ai_backend/devices/ecosystem.py`, `ai_backend/api/ecosystem_routes.py`):
   - Replaced static default secret string on `local-host` with per-instance `secrets.token_hex(32)`.
   - Companion endpoints (`/tasks`, `/tasks/{id}/status`, `/sync`, `/devices/{id}/heartbeat`) verify `X-Device-Id`, `X-Device-Token`, `X-Device-Timestamp`, and single-use `X-Device-Nonce` via `authenticate_request()`.
   - Replay reuse of an already-seen nonce raises `DeviceAuthError`.
   - Revoking `"local-host"` is rejected (`ValueError` / HTTP 400).
   - Cross-device tasks reject revoked or offline/unavailable execution devices.
4. **Secret-Free Diagnostics, Logs & Backups** (`ai_backend/core/diagnostics_backup.py`):
   - `RotatingRedactedLogger` sanitizes all message and detail fields using `redact_all_secrets()` before writing bounded JSONL logs (`max_bytes >= 4096`, `backup_count <= 10`).
   - `build_secret_free_config_backup()` masks `auth_token` (`"[REDACTED]"`).
   - `preview_or_restore_backup()` rejects records matching `contains_secret()` (`skipped_secrets` counter) and halts without silent overwrite unless `confirm_overwrite=True`.
5. **Loopback & SSRF Protection** (`ai_backend/config.py`, `ai_backend/devices/desktop_agent.py`, `server/desktopAutomation.ts`):
   - `is_loopback_url` strictly limits local `llama-server` URLs to `127.0.0.1`, `localhost`, and `::1`.
   - Browser launch blocks `file:`, `javascript:`, and `data:` URIs (`DesktopControlError`).
   - Desktop app execution uses `shell=False` and allowlisted binaries (`BLOCKED_BINARIES` blocks `cmd.exe`, `powershell`, `bash`, etc.).

## 2. Residual Tooling / Environment Notes
- Express/Vite lockfile packages (`server/`, `src/`) include pre-existing development/build tooling dependencies (`vite`, `vitest`, `electron` dev-tooling if installed externally) that were not modified in Phase 16; production deployments should keep Node/Python runtimes bound strictly to `127.0.0.1` loopback as configured.
- Live HTTP ASGI enforcement on FastAPI routes could not be executed in-container because `fastapi` and `httpx` are not installed; route syntax and authentication wiring were verified by AST inspection and unit tests on underlying services.
