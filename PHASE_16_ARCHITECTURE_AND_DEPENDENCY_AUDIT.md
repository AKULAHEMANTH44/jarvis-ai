# PHASE 16 — ARCHITECTURE AND DEPENDENCY AUDIT

## 1. Repository Dependency Map
```text
React Frontend (src/)
  ├─ HUD / Three.js Hologram + MediaPipe Gestures + Web Speech
  ├─ CommandCenter (AICoreOverview, SystemMonitorPanel, SystemHealthPanel,
  │                 DevicesCenterTab, UniversalTaskCenterPanel, MemoryCenter, Multimodal)
  ├─ src/services/localBrainClient.ts ──HTTP (loopback)──► Python Local AI Brain (ai_backend/, :8000)
  ├─ src/services/contextualAI.ts ──────HTTP (/api/*)───► Node Express Server (server/, :3000)
  └─ window.jarvisDesktop (IPC preload) ─────────────────► Electron Main Process (electron/main.cjs)

Python Local AI Brain (ai_backend/)
  ├─ app.py (FastAPI lifespan, CORS allowlist, bearer auth, routers)
  │    ├─ Brain & Model Routes (runtime/llama_cpp, runtime/llama_server, model_manager)
  │    ├─ Phase 11–13 Core (IntelligenceOrchestrator, UnifiedToolRegistry, AgentCoordinator,
  │    │                    RequestUnderstandingEngine, UnifiedTaskPlanner, ReflectionEngine)
  │    ├─ Persistence (SupportingMemoryStore SQLite + TaskCheckpointStore SQLite)
  │    ├─ Phase 14 Multimodal (LocalVoiceEngine, LocalVisionEngine, MultimodalCoordinator, Privacy)
  │    ├─ Phase 15 Ecosystem (DeviceEcosystemManager, DeviceCapabilityManager, API routes)
  │    └─ Phase 16 System Routes (SystemDiagnosticsAndBackupService, RotatingRedactedLogger)
  └─ Phase 9–11 Device Agents (TaskExecutionEngine, DevicePermissionManager,
                               FileSystemAgent, DocumentCreationAgent, ApplicationBuilderAgent,
                               DesktopControlAgent, BrowserControlAgent, MobileIntegrationAgent)

Mobile Companion Scaffolds (companion/)
  ├─ companion/android/JarvisSafBridge.kt (Kotlin SAF + Share Sheet + 6-digit pairing contract)
  └─ companion/ios/JarvisFilesBridge.swift (Swift UIDocumentPicker + App Intents contract)
```

## 2. Boundary & Non-Duplication Verification
- **Single Tool Execution Path**: Phase 11–12 planning (`UnifiedTaskPlanner`, `AgentCoordinator`) delegates exclusively to `UnifiedToolRegistry`, which wraps existing `FileSystemAgent`, `DocumentCreationAgent`, `ApplicationBuilderAgent`, `DesktopControlAgent`, `BrowserControlAgent`, and `MobileIntegrationAgent` without duplicating disk/app logic.
- **Unified Persistence Without Redundant DBs**: `SupportingMemoryStore` stores user preferences, project spaces, conflicts, retrieval audit, and conversation summaries; `TaskCheckpointStore` stores DAG plan checkpoints and idempotency fingerprints. `SystemDiagnosticsAndBackupService` reads/exports directly from these two stores and verifies SQLite `PRAGMA integrity_check(1)`.
- **Separation Between Express (`server/`) and Python (`ai_backend/`)**: Express serves the SPA + optional desktop/dev endpoints on port `3000` with `DEFAULT_LLM_MODE=LOCAL_ONLY`; Python serves local GGUF inference, planning, memory, multimodal, ecosystem, and diagnostics on loopback `127.0.0.1:8000`. Hardcoded `http://127.0.0.1:8000` in `UniversalTaskCenterPanel.tsx` was replaced with `localBrainClient.getBaseUrl()`.

## 3. Identified & Resolved Dependency Gaps
1. `ai_backend/api/ecosystem_routes.py`: Missing `List` import from `typing` caused `VerifyPairingRequest` model definition failure under FastAPI; fixed.
2. `ai_backend/devices/ecosystem.py`: Undefined type annotation `DeviceInfoModelConversion` on `check_health_statuses()` replaced with `List[Dict[str, Any]]`.
3. `src/components/CommandCenter/DevicesCenterTab.tsx`: Missing `'ipados'` option in pairing platform selector union added.
4. `package.json` runtime dependencies: No unpinned or wildcard `*` runtime dependencies added; optional cloud adapters (`geminiProvider.ts`, `groqProvider.ts`) remain isolated behind explicit opt-in modes.
