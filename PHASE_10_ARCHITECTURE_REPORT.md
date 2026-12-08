# JARVIS — Phase 10 Architecture Report: Local AI Brain Integration

## 1. Architectural Shift
Phase 10 establishes the local Python FastAPI + `llama.cpp` (GGUF) backend as the primary, offline-first intelligence engine for JARVIS. Core natural-language reasoning, question answering, summarization, planning, and tool proposal are executed locally on CPU via quantized GGUF models without requiring external AI API keys (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`), cloud inference endpoints, or internet connectivity.

The architecture strictly separates:
- **Generative Intelligence (`llama.cpp` GGUF Runtime)**: Produces natural-language responses and structured `<tool_call>` proposals. Never simulated by hardcoded replies, keyword templates, or SQLite lookups.
- **Supporting Persistent Memory (`SupportingMemoryStore` — SQLite WAL)**: Stores only user-approved, secret-filtered contextual records (preferences, project notes) retrieved as untrusted reference data. Explicitly labeled as supporting memory, never as a language model.
- **Deterministic Tool & Device Execution (Phase 9 Agents)**: Executes validated filesystem, document, application-builder, and desktop actions under `DevicePermissionManager` approval gates.

## 2. Reused Subsystems (No Duplication)
Phase 10 builds directly on existing Phase 2 and Phase 9 modules rather than rewriting them:
- **From Phase 2 (`ai_backend/`)**: `ModelManager`, `ModelRegistry`, `ConversationContextManager`, `ModelRuntime`, `LlamaCppRuntime`, `LlamaServerRuntime`, `security.py` (loopback validation, GGUF header checks, path traversal protection, secret redaction), `memory_monitor.py`.
- **From Phase 9 (`ai_backend/devices/`)**: `DeviceCapabilityManager`, `DevicePermissionManager`, `FileSystemAgent`, `DocumentCreationAgent`, `ApplicationBuilderAgent`, `DesktopControlAgent`, `MobileIntegrationAgent`, `TaskExecutionEngine`, `ResultVerificationEngine`.
- **From Frontend (`src/`)**: Three.js holographic environment, MediaPipe hand tracking & Gesture Studio, Voice assistant, Command Center layout, `contextualAI.ts` streaming contract (preserving existing `BACKEND`/`AUTO` behavior for backwards compatibility while adding `LOCAL_LLM` delegation).

## 3. High-Level Data Flow

```text
React Command Center (LocalBrainPanel / contextualAI.ts [provider='LOCAL_LLM'])
        │  Loopback HTTP / SSE only (127.0.0.1:8765)
        ▼
Modular FastAPI Routers (/ai_backend/api/)
  ├── health_routes.py   -> GET /api/ai/brain/health, /api/ai/brain/status
  ├── model_routes.py    -> GET /api/ai/brain/models, POST /load, /unload
  └── chat_routes.py     -> POST /chat, /chat/stream, /chat/cancel, /memories CRUD
        │
        ▼
IntelligenceOrchestrator (/ai_backend/core/intelligence_orchestrator.py)
  10-Stage Lifecycle:
  UNDERSTAND ─▶ RETRIEVE_CONTEXT ─▶ REASON ─▶ PLAN ─▶ IDENTIFY_TOOLS
     ─▶ CHECK_PERMISSIONS ─▶ EXECUTE ─▶ VERIFY ─▶ REFLECT ─▶ RESPOND
        │
        ├── OfflineStateManager       (5 explicit offline modes)
        ├── SupportingMemoryStore     (SQLite WAL, secret-filtered, approval-gated)
        ├── PromptManager             (<untrusted_context> isolation + rolling summary)
        ├── StreamingManager          (semaphore max_concurrent=1, timeout, cancellation)
        ├── ResponseProcessor         (strict tool schema validation, blocks self-approval)
        ├── ModelManager + Runtimes   (LlamaCppRuntime / LlamaServerRuntime — GGUF)
        └── Phase 9 Device Agents     (permission-enforced local tool execution)
```

## 4. Explicit Offline Runtime Modes
`OfflineBrainMode` guarantees honest state reporting with zero silent cloud fallback:

| Mode | Meaning | Chat Behavior |
|---|---|---|
| `LOCAL_MODEL_READY` | A valid GGUF model is loaded in memory and ready for inference. | Serves local inference & SSE streaming. |
| `LOCAL_MODEL_NOT_INSTALLED` | No valid `.gguf` files were detected in `ai_backend/models/`. | Returns clear error with installation instructions (HTTP 503). |
| `LOCAL_MODEL_LOADING` | A model load operation is currently in progress. | Reports loading state; prevents conflicting loads. |
| `LOCAL_MODEL_UNAVAILABLE` | Valid `.gguf` file(s) exist on disk, but none is currently loaded. | Instructs user to load a model first (HTTP 503). |
| `LOCAL_MODEL_ERROR` | Runtime or model load/inference failure occurred. | Exposes sanitized diagnostic message; never fakes an LLM reply. |

## 5. Security & Safety Boundaries
- **Loopback-Only Binding & Calls**: Backend and `localBrainClient.ts` enforce local loopback origins (`127.0.0.1` / `localhost`). Wildcard CORS is stripped.
- **Prompt Injection Isolation**: Retrieved SQLite memories, external context blocks, and trimmed conversation summaries are placed inside `<untrusted_context>...</untrusted_context>` delimiters with any embedded closing tags neutralized to `[/untrusted_context]`.
- **Tool Call Validation & Non-Self-Approval**: `ResponseProcessor` validates every `<tool_call>` JSON payload against `REGISTERED_TOOL_SCHEMAS`. Unknown tools, shell arguments (`shell`, `cmd`), and self-approval keys (`approval_token`, `auto_approve`) are rejected outright. Destructive or sensitive actions require explicit human approval via `DevicePermissionManager`.
- **Secret Filtering**: `SupportingMemoryStore` refuses to persist API keys/tokens and requires `user_approved=True`. Output logs and injected context pass through `redact_secrets`.
- **CPU/RAM Protection**: `StreamingManager` enforces a bounded concurrency semaphore (`max_concurrent=1` default for Intel i7-1185G7 16 GB RAM), per-request inference timeouts (HTTP 504), and immediate disconnect cleanup on `GeneratorExit` or explicit `/chat/cancel`.
