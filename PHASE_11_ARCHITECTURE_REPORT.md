# JARVIS — Phase 11 Architecture Report: Unified Intelligence & Tool Integration

## 1. Objective
Phase 11 unifies the Phase 10 local AI brain (`IntelligenceOrchestrator`, `ModelManager`, `PromptManager`, `ResponseProcessor`, `StreamingManager`, SQLite `SupportingMemoryStore`) with the Phase 9 universal device subsystem (`FileSystemAgent`, `DocumentCreationAgent`, `ApplicationBuilderAgent`, `DesktopControlAgent`, `BrowserControlAgent`, `MobileIntegrationAgent`, `DevicePermissionManager`, `ResultVerificationEngine`, `TaskExecutionEngine`) into one coherent, offline-first intelligent assistant.

No duplicate filesystem, document, memory, or permission engines were created.

## 2. Dependency & Integration Map

```text
React Command Center (src/components/CommandCenter/)
  ├── LocalBrainPanel.tsx          [Local Chat | Unified Plan & Tools | Agents & Registry]
  ├── UnifiedAssistantTab.tsx      [NEW: plan view, approvals, timeline, verification, registry]
  ├── UniversalTaskCenterPanel.tsx [PRESERVED: Phase 9 task manager]
  └── Hologram / Gestures / Voice  [PRESERVED untouched]
        │
        ▼ Loopback HTTP / SSE (http://127.0.0.1:8000) via src/services/localBrainClient.ts
Python FastAPI Backend (ai_backend/app.py)
  ├── Phase 2 Routes:  /api/ai/*
  ├── Phase 9 Routes:  /api/devices/*
  ├── Phase 10 Routes: /api/ai/brain/*  (health, model, chat, memories)
  └── Phase 11 Routes: /api/ai/unified/* [NEW: unified_routes.py]
        │
        ▼
IntelligenceOrchestrator (ai_backend/core/intelligence_orchestrator.py)
  ├── UnifiedToolRegistry    [NEW: core/tool_registry.py — 24 adapters wrapping Phase 9 agents]
  ├── AgentCoordinator       [NEW: core/agent_coordinator.py — 8 role contracts & allowlists]
  ├── UnifiedTaskPlanner     [NEW: core/task_planner.py — DAG, pause/resume/cancel/rollback]
  ├── ResponseProcessor      [UPGRADED: core/response_processor.py — <tool_call>, fenced JSON, <task_plan>, <think> strip]
  ├── StreamingManager       [REUSED: max_concurrent=1, timeout, cancellation]
  ├── SupportingMemoryStore  [REUSED: SQLite WAL supporting memory, never an LLM]
  └── TaskExecutionEngine    [REUSED: Phase 9 agents + DevicePermissionManager + ResultVerificationEngine]
```

Existing Node/TypeScript services (`server.ts`, `server/routes.ts`, `src/services/toolRegistry.ts`, `src/services/planningEngine.ts`, `src/services/agentOrchestrator.ts`, `src/services/permissionManager.ts`, `src/services/conversationManager.ts`, `src/services/contextualAI.ts`) remain preserved and backwards compatible for existing Vitest suites and legacy UI features.

## 3. New & Modified Files

### New Files
- `ai_backend/core/tool_registry.py` — `UnifiedToolRegistry`, `ToolSpec`, `RiskLevel`, `ToolAvailability`, 9-point independent Python validator, 24 Phase 9 agent adapters, bounded `ThreadPoolExecutor` timeout wrapper, operation fingerprinting.
- `ai_backend/core/agent_coordinator.py` — `AgentCoordinator`, `AgentContract` (8 roles), tool allowlist enforcement, delegation recursion limit (`MAX_DELEGATION_DEPTH = 3`), activity counters.
- `ai_backend/core/task_planner.py` — `UnifiedTaskPlanner`, `UnifiedTaskPlan`, `PlannedStep`, DAG dependency & cycle validator, priority scheduler, safe bounded parallelism (`max_parallel = 2` LOW-risk read-only only), pause/resume/cancel/rollback, retry limits (`<= 2`), multi-turn clarification slot filling, duplicate operation prevention.
- `ai_backend/api/unified_routes.py` — FastAPI router mounted at `/api/ai/unified/*`.
- `src/components/CommandCenter/UnifiedAssistantTab.tsx` — Unified task planner, approval UI, live SSE execution timeline, verification evidence, and agent/tool registry views.
- `ai_backend/tests/test_phase11_unified_intelligence.py` — Automated test suite covering all 18 categories (A–R) with mocked local LLM inference.

### Modified Files
- `ai_backend/core/response_processor.py` — Added `UnifiedToolRegistry` validation path, fenced ```` ```json ```` fallback for smaller local models, `<task_plan>` extraction, and `<think>...</think>` stripping.
- `ai_backend/core/intelligence_orchestrator.py` — Wired `tool_registry`, `agent_coordinator`, and `task_planner`; added `_generate_plan_with_local_llm` (bounded 1 repair retry), `plan_unified_task`, and `stream_plan_sse` (with `GeneratorExit` cancellation); routed validated tool calls through `agent_coordinator.delegate_tool`.
- `ai_backend/core/__init__.py` — Re-exported Phase 11 core classes.
- `ai_backend/api/__init__.py` — Exported `create_unified_router`.
- `ai_backend/app.py` — Mounted `create_unified_router(orchestrator, require_auth)`.
- `src/services/localBrainClient.ts` — Added typed methods for `/api/ai/unified/*` (including SSE plan progress streaming).
- `src/components/CommandCenter/LocalBrainPanel.tsx` — Added sub-tab switcher (`Local Chat` | `Unified Plan & Tools` | `Agents & Registry`) preserving existing Local Chat untouched.

## 4. Resource Controls (Intel i7-1185G7 / 16 GB RAM)
- **Inference concurrency**: Capped at `1` (`StreamingManager`).
- **Parallel tool execution**: Capped at `2` workers, strictly limited to `LOW`-risk read-only `parallel_safe` steps.
- **Step & plan caps**: `MAX_STEPS_PER_TURN = 12`, `MAX_STEP_RETRIES = 2`, `MAX_DELEGATION_DEPTH = 3`.
- **LLM plan repair retries**: Strictly bounded to **1** repair prompt if malformed JSON is emitted.
- **Tool execution timeouts**: Every tool has an explicit timeout (`5s`–`60s`) raising `ToolTimeoutError` (HTTP 504).
- **Disconnect cleanup**: Closing an SSE stream triggers `GeneratorExit`, cancelling active plan execution or inference immediately.
