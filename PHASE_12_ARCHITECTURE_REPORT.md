# JARVIS Phase 12 — Architecture Report

**Phase:** Phase 12 — Advanced Reasoning, Planning & Autonomous Task Coordination  
**Repository:** `AKULAHEMANTH44/jarvis-ai`  
**Target Hardware:** Intel Core i7-1185G7, 16 GB RAM, CPU-only (Windows)  
**Status:** `IMPLEMENTED — REAL-MODEL, WINDOWS & MOBILE VERIFICATION PENDING`

---

## 1. Architectural Principle: Extend, Never Duplicate

Phase 12 builds directly on Phases 1–11 without creating a parallel orchestrator, competing task engine, or separate tool registry:

- **Single Orchestrator:** `ai_backend/core/intelligence_orchestrator.py` (`IntelligenceOrchestrator`) remains the single entry point coordinating offline state, local LLM inference, memory, understanding, planning, execution, and reflection.
- **Single Tool Registry:** `ai_backend/core/tool_registry.py` (`UnifiedToolRegistry`, 24 validated Phase 9 adapters) remains the sole interface to device actions.
- **Single Permission & Audit Layer:** All state-changing operations continue to pass through Phase 9 `DevicePermissionManager` and its audit log.
- **Zero Mandatory External AI Dependencies:** No Gemini, OpenAI, Groq, Anthropic, or cloud inference API keys are required. All core understanding, planning, checkpointing, and reflection run locally offline.

---

## 2. Phase 12 Layered Architecture

```text
React Command Center (UnifiedAssistantTab.tsx / localBrainClient.ts)
        │  HTTP (127.0.0.1 loopback only)
        ▼
FastAPI Unified Routes (ai_backend/api/unified_routes.py)
        │
        ▼
IntelligenceOrchestrator (ai_backend/core/intelligence_orchestrator.py)
  ├── RequestUnderstandingEngine (ai_backend/core/request_understanding.py)
  │     └── 9-field StructuredIntent, follow-up corrections, tool-hallucination filter
  ├── UnifiedTaskPlanner (ai_backend/core/task_planner.py)
  │     └── Dependency graph, cycle check, conflict serialization, bounded parallel read-only
  ├── AgentCoordinator (ai_backend/core/agent_coordinator.py)
  │     └── 8 role contracts, input/output schemas, AgentMessage bus (80-message loop guard)
  ├── ReflectionEngine (ai_backend/core/reflection_engine.py)
  │     └── Step reflection, safe non-destructive replanning (cap 2), final verification report
  ├── TaskCheckpointStore (ai_backend/core/checkpoint_store.py)
  │     └── SQLite WAL atomic snapshots, restart recovery, session fingerprints, redaction
  └── UnifiedToolRegistry (ai_backend/core/tool_registry.py)
        └── Phase 9 Device Agents (Filesystem, Document, AppBuilder, Desktop, Browser, Mobile)
```

---

## 3. New & Upgraded Modules

### New Python Core Modules
| File | Responsibility |
| --- | --- |
| `ai_backend/core/checkpoint_store.py` | SQLite WAL persistence (`task_checkpoints`, `session_fingerprints`, `pending_clarifications`) with parameterized queries and secret redaction. |
| `ai_backend/core/request_understanding.py` | Deep 9-field `StructuredIntent` extraction, multi-part decomposition, follow-up correction merging, `<intent>` XML/JSON local-LLM parsing, and honest offline fallback labeling. |
| `ai_backend/core/reflection_engine.py` | Per-step `StepReflection`, destructive/high-risk guard (`is_destructive_or_high_risk`), safe non-destructive recovery proposal (`propose_recovery_steps`), and `build_final_verification_report`. |

### Upgraded Python Modules & API Routes
| File | Key Additions |
| --- | --- |
| `ai_backend/core/agent_coordinator.py` | `input_schema`/`output_schema` on `AgentContract`, `AgentMessage` dataclass, `send_message()`/`get_messages()` with `MAX_MESSAGES_PER_PLAN = 80`, audit logging hook. |
| `ai_backend/core/task_planner.py` | Dependency edges, cycle detection, `paths_conflict()` serialization, bounded parallel read-only execution (`max_parallel = 2`, auto-drops to `1` on low RAM), `expected_output`, `verification_criteria`, `potential_failure_points`, `alternative_plans`, `replan_failed_step()`, `recover_from_checkpoints()`, forced `max_retries = 0` on destructive/high-risk/overwrite steps. |
| `ai_backend/core/intelligence_orchestrator.py` | Wires `checkpoint_store`, `understanding_engine`, `reflection_engine`, `_analyze_intent_with_local_llm()`, `understand_request()`, and live host memory snapshots into `UnifiedTaskPlanner`. |
| `ai_backend/core/__init__.py` | Re-exports all Phase 12 classes and helpers. |
| `ai_backend/api/unified_routes.py` | Added `POST /api/ai/unified/understand`, `POST /api/ai/unified/plans/{plan_id}/replan`, `GET /api/ai/unified/plans/{plan_id}/reflection`, `GET /api/ai/unified/history`, and `GET /api/ai/unified/messages`. |
| `ai_backend/app.py` | Initializes `TaskCheckpointStore(cfg.models_dir.parent / "data" / "jarvis_checkpoints.db")` and passes it into `IntelligenceOrchestrator`. |

### Upgraded Frontend Modules
| File | Key Additions |
| --- | --- |
| `src/services/localBrainClient.ts` | Typed Phase 12 fields (`UnifiedPlanStep`, `UnifiedTaskPlan`, `FinalVerificationReport`, `UnifiedTaskHistoryItem`) and methods `replanUnifiedPlan`, `getUnifiedPlan`, `listUnifiedHistory`. |
| `src/components/CommandCenter/UnifiedAssistantTab.tsx` | Checkpoint History drawer, dependency edge labels (`dep → step_id`), `parallel read-only` and retry badges, recovery hints, **Replan & Recover** trigger, Final Verification Report card, and free-RAM / worker-cap bar. Existing hologram, gestures, voice, chat, `LocalBrainPanel`, and `UniversalTaskCenterPanel` remain intact. |

---

## 4. Storage Layout

- **Checkpoint Database:** `ai_backend/data/jarvis_checkpoints.db` (SQLite in WAL mode).
- **Tables:** `task_checkpoints`, `session_fingerprints`, `pending_clarifications`.
- **Supporting Memory:** Existing Phase 10 SQLite memory remains separate and supportive; it is never represented as an LLM.
