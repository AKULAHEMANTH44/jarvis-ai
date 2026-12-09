# JARVIS RC1 — ANDROID BUILD AND TEST CHECKLIST

**Source Files**:
- `companion/android/JarvisSafBridge.kt`
- `companion/android/README.md`
- Backend Ecosystem API: `ai_backend/api/ecosystem_routes.py`, `ai_backend/devices/ecosystem.py`

> **Current Status**: `JarvisSafBridge.kt` is a verified Kotlin architecture/protocol scaffold. It has **NOT** yet been compiled with Gradle or executed on a physical Android phone/tablet or Android Emulator.

---

## 1. Android Studio Project Setup & Build

- [ ] **Create/Open Android Studio Kotlin Project**
  - Set `minSdk = 26`, `targetSdk = 35`, `compileSdk = 35`.
  - Add AndroidX dependencies (`androidx.core:core-ktx`, OkHttp/Ktor client for LAN REST calls, Jetpack Compose or Activity Result APIs).
  - Copy `companion/android/JarvisSafBridge.kt` into package `com.jarvis.companion.saf`.
- [ ] **Configure `AndroidManifest.xml` & `FileProvider`**
  - Declare `android.permission.INTERNET` (LAN communication to Windows/Linux JARVIS host).
  - Do **NOT** request `MANAGE_EXTERNAL_STORAGE` (JARVIS uses Storage Access Framework only).
  - Configure `<provider android:name="androidx.core.content.FileProvider" ...>` matching the `authority` passed to `JarvisSafBridge.buildShareSheetIntent()`.
  - Add `usesCleartextTraffic="true"` (or a `network_security_config.xml` scoped strictly to local RFC1918 LAN IP) only if connecting over `http://` on a trusted home LAN.
- [ ] **Compile Debug APK**
  ```bash
  ./gradlew assembleDebug
  ./gradlew testDebugUnitTest
  ```
  - [ ] Confirm zero Kotlin compilation errors (`JarvisSafBridge.kt` resolves `Intent`, `Uri`, `FileProvider`).

---

## 2. Device Pairing & Replay-Protected Authentication Test

Ensure the JARVIS Python host (`uvicorn ai_backend.app:app --host <LAN_IP> --port 8000` or loopback port-forwarded `adb reverse tcp:8000 tcp:8000`) is reachable from the test device/emulator.

- [ ] **6-Digit Pairing Challenge Flow**
  1. In JARVIS Web UI (**Command Center → Local AI Brain → Devices Center**), create a pairing code for platform `android`.
  2. Enter the 6-digit code in the Android companion and verify `POST /api/ai/ecosystem/pairing/verify` returns `device_id`, `session_token`, `expires_at`, and approved capabilities.
  3. Confirm pairing fails cleanly if an expired or wrong 6-digit code is submitted.
- [ ] **Signed Header Enforcement & Replay Rejection**
  - Verify Android companion sends `X-Device-Id`, `X-Device-Token`, `X-Device-Timestamp`, and unique `X-Device-Nonce` on `/heartbeat`, `/tasks`, and `/sync`.
  - Replay the exact same `(X-Device-Timestamp, X-Device-Nonce)` header pair twice; confirm backend returns HTTP `401/403` (`REPLAY_NONCE_REJECTED`).
- [ ] **Real Health & Offline Transition**
  - Stop companion heartbeats beyond timeout or disconnect Wi-Fi; confirm host marks device offline (never falsely shows `connected`).
  - Attempt creating a cross-device task targeting the offline device; confirm backend rejects it cleanly.

---

## 3. Android SAF, Export, Share Sheet & Sync Acceptance

- [ ] **Folder Access via SAF (`ACTION_OPEN_DOCUMENT_TREE`)**
  - Launch `JarvisSafBridge.buildOpenFolderIntent()` via Activity Result launcher.
  - Select a test folder (e.g., `Documents/JARVIS_Test`), invoke `JarvisSafBridge.persistFolderPermission(context, treeUri)`.
  - Force-stop and reopen the app; confirm `contentResolver.persistedUriPermissions` retains access ONLY to the chosen tree (no broad storage scan).
- [ ] **Document Export via SAF (`ACTION_CREATE_DOCUMENT`)**
  - Launch `JarvisSafBridge.buildCreateDocumentIntent("jarvis-summary.pdf", "application/pdf")`.
  - Write sample bytes from JARVIS host via `JarvisSafBridge.writeBytesToDocument()` and confirm readable PDF opens in Android viewer.
- [ ] **Share Sheet (`buildShareSheetIntent`)**
  - Share an exported file via Android system chooser (`Intent.createChooser`); confirm receiving app opens it without `FileUriExposedException`.
- [ ] **Task Sync & Conflict Protection**
  - Create a task on Windows host targeting the paired Android device, accept/update on Android, and confirm bidirectional state sync.
  - Simulate concurrent version mismatch on `/sync`; confirm `DeviceConflictError` prevents silent overwrite.
- [ ] **Revocation & Clean Recovery**
  - Click **Revoke** for the Android device in **Devices Center**.
  - Confirm subsequent Android API requests fail immediately (`DEVICE_REVOKED`) until user explicitly re-pairs.
