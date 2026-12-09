# PHASE 16 — MOBILE ACCEPTANCE READINESS (ANDROID & iOS/iPadOS)

## 1. Honest Classification Summary
All Android and iOS/iPadOS companion files are **protocol contracts and native bridge scaffolds** (`companion/android/JarvisSafBridge.kt`, `companion/ios/JarvisFilesBridge.swift`), paired with Python backend pairing/authentication/capability APIs (`ai_backend/devices/ecosystem.py`, `ai_backend/api/ecosystem_routes.py`) and the React `DevicesCenterTab` UI (`src/components/CommandCenter/DevicesCenterTab.tsx`).

- **NOT Built or Executed on Physical Mobile Hardware**: Gradle (Android Studio) and Xcode builds were NOT run in this Linux sandbox, and no physical Android phone, Android tablet, iPhone, or iPad was connected.
- **Protocol & Boundary Logic Automated-Tested**: Backend 6-digit pairing challenge verification, session token issuance/expiry, single-use nonce replay blocking, device capability gating (e.g., blocking `terminal_approved` on iOS/iPadOS), heartbeat tracking, sync conflict detection, and device revocation are all covered by automated tests in `test_phase15_ecosystem.py` and `test_phase16_integration.py`.

## 2. Android Companion Readiness
- **Source**: `companion/android/JarvisSafBridge.kt` & `companion/android/README.md`.
- **Designed Permission Boundaries**: Storage Access Framework (`ACTION_OPEN_DOCUMENT_TREE`, `ACTION_CREATE_DOCUMENT`), Android Share Sheet (`Intent.createChooser`), explicit app intents, no silent background storage scanning.
- **Phase 16 Backend Additions**: Companion `/tasks`, `/sync`, and `/heartbeat` calls enforce `X-Device-Id`, `X-Device-Token`, `X-Device-Timestamp`, and single-use `X-Device-Nonce`.
- **Remaining Before Production**: Import into Android Studio (`minSdk 26 / targetSdk 35`), compile APK, test SAF URI persistence and LAN pairing against the Windows host.

## 3. iOS & iPadOS Companion Readiness
- **Source**: `companion/ios/JarvisFilesBridge.swift` & `companion/ios/README.md`.
- **Designed Permission Boundaries**: `UIDocumentPickerViewController` with security-scoped bookmarks, `forExporting` exports, `UIActivityViewController` share sheet, and user-triggered App Intents (`iOS 16+`).
- **Phase 16 UI Fix**: Added `'ipados'` to the pairing platform union & selector in `DevicesCenterTab.tsx`.
- **Remaining Before Production**: Open in Xcode on macOS, sign bundle, and test pairing + security-scoped file export on a physical iPhone/iPad or iOS Simulator.
