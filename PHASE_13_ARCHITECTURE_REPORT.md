# JARVIS Phase 13 — Architecture Report

**Phase:** Phase 13 — Long-Term Memory & Personalized Intelligence  
**Repository:** `AKULAHEMANTH44/jarvis-ai`  
**Status:** `IMPLEMENTED — REAL-MODEL, WINDOWS & MOBILE VERIFICATION PENDING`

---

## 1. Non-Duplicative Design

Phase 13 extends existing Phases 1–12 components directly in place without adding a competing memory database, separate task store, or parallel orchestrator:

- **Single Memory Store (`ai_backend/core/memory_store.py`):** Upgrades `SupportingMemoryStore` in `ai_backend/data/jarvis_memory.db` (SQLite WAL) using safe `ALTER TABLE` schema migrations, preserving 100% backwards compatibility with Phases 10–12 callers.
- **Single Checkpoint Store (`ai_backend/core/checkpoint_store.py`):** `CrossSessionContinuityManager` reads directly from the existing Phase 12 `TaskCheckpointStore` (`jarvis_checkpoints.db`).
- **Single Orchestrator (`ai_backend/core/intelligence_orchestrator.py`):** Wires `MemoryRetrievalEngine`, `MemoryLifecycleManager`, `LocalEmbeddingProvider`, and `CrossSessionContinuityManager` into the existing 10-stage local AI lifecycle.
- **Strict Role Separation:** SQLite memory is strictly a **supporting** layer supplying user-approved context to the local GGUF model. It is never presented as an independent language model.

---

## 2. Layered Component Diagram

```text
React Command Center → AI Core → Memory Center Tab (MemoryCenterTab.tsx)
        │  HTTP (127.0.0.1 loopback only, via LocalBrainClient)
        ▼
FastAPI Memory Center Router (ai_backend/api/memory_routes.py)
  /api/ai/memory-center/{overview,memories,search,correct,export,
                         conflicts,lifecycle/run,projects,summaries,
                         retrievals,continuity}
        │
        ▼
IntelligenceOrchestrator (ai_backend/core/intelligence_orchestrator.py)
  ├── SupportingMemoryStore (ai_backend/core/memory_store.py — SQLite WAL)
  │     ├── memories (personal + project-scoped records, lifecycle metadata)
  │     ├── projects (isolated project intelligence spaces)
  │     ├── memory_conflicts (non-destructive conflict resolution queue)
  │     ├── conversation_summaries (rolling & saved session summaries)
  │     └── retrieval_audit (retrieval history & token-budget telemetry)
  ├── MemoryRetrievalEngine & LocalEmbeddingProvider (memory_intelligence.py)
  ├── MemoryLifecycleManager (memory_intelligence.py)
  ├── CrossSessionContinuityManager → Phase 12 TaskCheckpointStore
  └── PromptManager (untrusted-context isolation + memory usage guard)
```

---

## 3. Files Added & Modified

| Path | Change | Purpose |
| --- | --- | --- |
| `ai_backend/core/memory_store.py` | Upgraded | Extended SQLite WAL schema, safe migrations, project spaces, conflict queue, summaries, retrieval audit, secret filter, tag neutralization, export, health metrics. |
| `ai_backend/core/memory_intelligence.py` | New | `LocalEmbeddingProvider`, `MemoryRetrievalEngine`, `MemoryLifecycleManager`, `CrossSessionContinuityManager`, `estimate_tokens`. |
| `ai_backend/core/prompt_manager.py` | Upgraded | Added `MEMORY_USAGE_GUARD` and control-tag neutralization across summaries, memories, and context blocks. |
| `ai_backend/core/intelligence_orchestrator.py` | Upgraded | Wired retrieval, lifecycle, continuity, optional `project_id` / `memory_token_budget`, and rolling conversation summary persistence. |
| `ai_backend/core/__init__.py` | Upgraded | Re-exported Phase 13 classes and helpers. |
| `ai_backend/api/memory_routes.py` | New | FastAPI router for `/api/ai/memory-center/*` behind `require_auth`. |
| `ai_backend/api/chat_routes.py` | Upgraded | Added optional `project_id` and `memory_token_budget` to `BrainChatRequest`. |
| `ai_backend/api/__init__.py` & `ai_backend/app.py` | Upgraded | Exported and mounted `create_memory_router`. |
| `src/services/localBrainClient.ts` | Upgraded | Added Phase 13 TypeScript interfaces and Memory Center HTTP client methods. |
| `src/components/CommandCenter/MemoryCenterTab.tsx` | New | Full Memory Center UI (overview, search, edit/correct, delete, export, projects, summaries, retrieval history, unfinished tasks). |
| `src/components/CommandCenter/LocalBrainPanel.tsx` | Upgraded | Added `Memory Center` tab alongside `Local Chat`, `Unified Plan & Tools`, and `Agents & Registry`. |
| `ai_backend/tests/test_phase13_long_term_memory.py` | New | Automated suite covering Categories A–N (13 test methods). |
| `ai_backend/tests/test_phase13_real_model.py` | New | Separate real-GGUF integration test covering Category O (skips cleanly when absent). |
