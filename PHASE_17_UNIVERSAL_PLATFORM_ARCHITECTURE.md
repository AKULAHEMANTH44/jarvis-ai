# PHASE 17 — UNIVERSAL PLATFORM ARCHITECTURE

## 1. Objective & Paradigm Shift
Phases 1–16 delivered JARVIS as an offline-first single-operator workstation application requiring local Python tooling, local GGUF model files, and local device bridges. Phase 17 extends—without removing or breaking Phases 1–16—JARVIS into a **Universal Online Platform**: any user on a laptop, desktop, Android phone, iPhone, or tablet opens the web application in a standard browser, signs in, and accesses JARVIS without installing Python, downloading GGUF weights, entering personal API keys, or configuring local backends.

## 2. Topology & Component Architecture
```
[Laptop / Desktop / Android / iPhone / Tablet Browser]
                         │
            HTTPS + Bearer Session Token (JS memory only)
                         ▼
         ┌────────────────────────────────┐
         │  Node.js Express Gateway (:3000)│
         │  - server.ts                   │
         │  - server/config.ts            │
         │  - server/platformRoutes.ts    │
         │  - server/platformStore.ts     │
         │  - server/documentGenerator.ts │
         │  - server/centralGateway.ts    │
         └───────────────┬────────────────┘
                         │ Private Server-to-Server Auth
        ┌────────────────┴────────────────┐
        ▼                                 ▼
[Private Self-Hosted AI Server]   [Python AI Brain (:8000, Optional/Peer)]
 - CENTRAL_AI_ENDPOINT             - ai_backend/runtime/central_inference_runtime.py
 - llama-server / vLLM GGUF        - ai_backend/platform/store.py (SQLite WAL)
 - CENTRAL_AI_AUTH_TOKEN           - ai_backend/api/platform_routes.py
                                   - Phases 11-16 Agents, Memory, Multimodal
```

## 3. Repository Integration Summary
- **Server Config & Migration (`server/config.ts`, `.env.example`, `server/.env.example`, `ai_backend/.env.example`)**:
  - Introduces `CENTRAL_AI_ENDPOINT`, `CENTRAL_AI_MODEL`, `CENTRAL_AI_TIMEOUT_MS`, `CENTRAL_AI_AUTH_TOKEN`, `PUBLIC_APP_URL`, `CORS_ORIGINS`, `DATABASE_URL`, `REDIS_URL`, `OBJECT_STORAGE_DIR`, `SESSION_SECRET`, `COOKIE_SIGNING_SECRET`, and rate-limit settings.
  - Safely migrates legacy `LOCAL_LLM_*` settings while logging explicit non-secret startup warnings.
- **Central Inference Gateway (`server/centralGateway.ts`, `ai_backend/runtime/central_inference_runtime.py`, `ai_backend/model_manager.py`)**:
  - Proxies chat & SSE streaming exclusively server-side so internal inference endpoints and bearer credentials never reach browser JavaScript.
- **Multi-Tenant Persistence (`server/platformStore.ts`, `ai_backend/platform/store.py`)**:
  - Authoritative server-side user authentication, per-user conversations, explicit opt-in cloud memory, task checkpoints, isolated document/scaffold object storage, companion device registry, and security audit logs.
- **Universal Responsive UI (`src/services/platformClient.ts`, `src/components/Platform/AuthPortal.tsx`, `src/components/Platform/UniversalPlatformWorkspace.tsx`)**:
  - Responsive workspace wired into `CommandCenterDashboard.tsx`, `CommandSidebar.tsx`, and `SystemHeader.tsx` (also directly launchable via `?cloud=1`).

## 4. Compatibility with Phases 1–16
- Existing local-first routes (`/api/llm/*`, `/api/desktop/*`, `/api/dev/*`, `/api/ai/*`), 3D holographic spatial canvas, optical/gesture tracking, voice console, and Electron/mobile companion scaffolds remain intact and verified.
