# JARVIS Render Deployment Architecture

## 1. End-to-End Topology

```
[Windows / macOS / Linux / Android / iOS Browsers & Companions]
                          │
                          ▼ HTTPS
[Google AI Studio Frontend + Node BFF (server.ts, port 3000)]
   • Serves React UI + client assets
   • Holds private server-side CENTRAL_AI_ENDPOINT, CENTRAL_AI_AUTH_TOKEN, SESSION_SECRET
                          │
                          ▼ HTTPS + Bearer Auth (x-forwarded-proto checked)
[Render Web Service: jarvis-central-backend (ai_backend/app.py)]
   • Uvicorn ASGI (--host 0.0.0.0 --port $PORT --workers 1 --timeout-graceful-shutdown 30)
   • Auth, RBAC, Conversations, Project-Isolated Memory, Documents, Device Pairing
   • Mounted APIs: /api/ai/platform/*, /api/v1/platform/*, /api/ai/*, /v1/*, /health
   • Persistence: Render Persistent Disk (/var/data) or Managed PostgreSQL (DATABASE_URL)
                          │
                          ▼ Server-to-Server Private Network / HTTPS (optional split worker)
[Private Self-Hosted GGUF / llama-server Inference Compute Node (4–8+ GB RAM / GPU)]
   • Runs quantized GGUF open-weight models (e.g., Qwen2.5-3B/7B) with ZERO cloud AI API dependency
```

## 2. Preserved Subsystems (Phases 1–17)

- **Phases 1–12**: Local holographic UI, reasoning & planning orchestrator (`IntelligenceOrchestrator`), task checkpoints, and document agent (PDF/DOCX/XLSX/PPTX/CSV/HTML/MD/TXT).
- **Phase 13**: Project-isolated `SupportingMemoryStore` and multi-tenant `user_memories` (`project_id`, no auto-saving conversations into permanent memory).
- **Phase 14**: Multimodal coordinator routes (`/api/ai/multimodal/*`) and temporary privacy cleanup on shutdown.
- **Phase 15**: Cross-device pairing, nonce replay protection, optimistic version concurrency, health-checked status, and Windows/Android/iOS companion compatibility (`/api/ai/ecosystem/*`, `/api/ai/devices/*`, `/api/v1/platform/devices/*`).
- **Phases 16–17**: Recovery diagnostics, centralized `TenantPlatformStore`, and `CentralInferenceRuntime` without adding any mandatory external AI provider.

## 3. Why Central Gateway & Inference Split Is Recommended on Render

Installing `llama-cpp-python` inside standard Render Python web instances compiles C++ extensions that often exceed 512 MB build/runtime memory limits, and keeping 3B–7B GGUF weights resident inside a web container consumes 2.5–6+ GB RAM. Separating:
1. **`jarvis-central-backend`** (`ai_backend/requirements-render.txt`, slim FastAPI gateway + DB + document/device APIs), and
2. **Self-hosted GGUF `llama-server` / GPU worker** (`CENTRAL_AI_ENDPOINT`, `JARVIS_AI_RUNTIME=central`)

prevents cold-start health-check timeouts and keeps web API scaling decoupled from model RAM.
