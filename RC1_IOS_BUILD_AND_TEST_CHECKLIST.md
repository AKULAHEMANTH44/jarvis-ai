# JARVIS RC1 — iOS & iPadOS BUILD AND TEST CHECKLIST

**Source Files**:
- `companion/ios/JarvisFilesBridge.swift`
- `companion/ios/README.md`
- Backend Ecosystem API: `ai_backend/api/ecosystem_routes.py`, `ai_backend/devices/ecosystem.py`

> **Current Status**: `JarvisFilesBridge.swift` is a verified Swift protocol/framework bridge scaffold targeting **iOS 16+ / iPadOS 16+**. It has **NOT** yet been compiled with Xcode on macOS or tested on a physical iPhone/iPad or iOS Simulator.

---

## 1. Xcode Project Setup & Build (macOS Required)

- [ ] **Create/Open Xcode App Project**
  - Target: `iOS App` supporting both `iPhone` and `iPad` destinations, minimum deployment target **iOS 16.0**.
  - Add `companion/ios/JarvisFilesBridge.swift` to the app target.
  - Verify frameworks link cleanly: `Foundation`, `UIKit`, `UniformTypeIdentifiers`, and `AppIntents` (for user-triggered Shortcuts actions).
- [ ] **Signing, Sandboxing & `Info.plist` Setup**
  - Configure Team & unique Bundle Identifier (e.g., `com.jarvis.companion.ios`).
  - If testing over trusted local LAN HTTP (`http://<HOST_LAN_IP>:8000`), add `NSLocalNetworkUsageDescription` in `Info.plist` (and `NSAppTransportSecurity` exception scoped only to dev testing, or use TLS proxy).
  - Do **NOT** bypass iOS sandbox; rely exclusively on `UIDocumentPickerViewController` and security-scoped bookmarks.
- [ ] **Build & Unit Test**
  ```bash
  xcodebuild -scheme JarvisCompanion -destination 'platform=iOS Simulator,name=iPhone 15' clean build
  ```
  - [ ] Confirm zero Swift compiler/linker errors across iPhone and iPad destinations.

---

## 2. Device Pairing, Capability Gating & Security Tests

- [ ] **6-Digit Pairing Challenge (`ios` and `ipados`)**
  1. In JARVIS Web UI (**Command Center → Local AI Brain → Devices Center**), generate a 6-digit pairing code selecting `ios` (iPhone) or `ipados` (iPad).
  2. Complete pairing from the Apple device via `POST /api/ai/ecosystem/pairing/verify`.
  3. Confirm invalid/expired codes are rejected and valid pairing stores the scoped `session_token`.
- [ ] **Capability Boundary Check (OS Constraints Honored)**
  - Inspect `GET /api/ai/ecosystem/devices` and `/capabilities` for the paired iOS/iPadOS device.
  - Verify capabilities blocked by Apple sandboxing (such as `terminal_approved` or arbitrary background filesystem access) are strictly reported as **denied/unavailable** and rejected if requested.
- [ ] **Authenticated Request & Nonce Replay Protection**
  - Send `/heartbeat`, `/tasks`, and `/sync` with `X-Device-Id`, `X-Device-Token`, `X-Device-Timestamp`, and unique `X-Device-Nonce`.
  - Confirm re-sending a used nonce fails with `401/403`.

---

## 3. Files App Picker, Security-Scoped Bookmarks & Export Tests

- [ ] **Folder Selection & Security-Scoped Bookmark Persistence**
  - Present `JarvisFilesBridge.makeFolderPicker(delegate:)` (`forOpeningContentTypes: [.folder], asCopy: false`).
  - Persist returned URL bookmark (`url.bookmarkData(options: .minimalBookmark)` or security-scoped access) and wrap reads/writes inside `JarvisFilesBridge.withSecurityScopedAccess(url:)`.
  - Relaunch app and confirm access works only for user-selected folder(s).
- [ ] **Document Export (`forExporting`)**
  - Receive a generated document (e.g., `.pdf`, `.docx`, `.xlsx`) from the JARVIS host and export via `JarvisFilesBridge.makeDocumentExportPicker(fileURLs:delegate:)`.
  - Confirm file appears in the user-chosen Files app destination (`On My iPhone` / `iCloud Drive`).
- [ ] **Share Sheet (`UIActivityViewController`)**
  - Trigger `JarvisFilesBridge.makeShareSheet(items:)`; verify iPad popover anchor is configured on `iPadOS` (`popoverPresentationController`) so presentation does not crash on iPad!
- [ ] **App Intents / Shortcuts Verification (iOS 16+)**
  - Trigger a user-initiated App Intent action; confirm no silent unprompted device mutation occurs.
- [ ] **Revocation & Offline Check**
  - Revoke the paired iPhone/iPad from **Devices Center**; confirm subsequent companion requests immediately return unauthorized and cannot resume until re-paired.
