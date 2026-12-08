# JARVIS Phase 12 — Task Planning Report

**Module:** `ai_backend/core/task_planner.py` (`UnifiedTaskPlanner`)  
**Status:** `VERIFIED WITH MOCK LLM + REAL PHASE 9 AGENTS — REAL GGUF VERIFICATION PENDING`

---

## 1. Plan & Step Structure

Phase 12 upgrades `UnifiedTaskPlan` and `UnifiedPlanStep` so every step declares explicit execution and verification contracts:

- `step_id`, `title`, `tool_name`, `agent_role`, `priority`
- `inputs` (validated against `UnifiedToolRegistry` schemas)
- `expected_output` (human-readable deliverable description)
- `verification_criteria` (concrete post-condition checked after execution)
- `depends_on` (explicit upstream `step_id` references)
- `target_paths` (normalized file/directory paths touched by the step)
- `estimated_memory_mb` (resource hint used by the scheduler)
- `read_only` / risk classification (controls parallel execution and retry eligibility)
- `max_retries` (forced to `0` for destructive, high-risk, or overwrite operations)
- `reflection` (attached `StepReflection` after execution)

Plan-level metadata includes:

- `resource_estimate` (free host RAM snapshot, peak estimated memory, effective parallel worker cap)
- `potential_failure_points` (anticipated risks such as missing paths, existing files, or unavailable tools)
- `alternative_plans` (non-destructive fallback strategies documented up front)
- `replan_count` (bounded by `MAX_REPLANS_PER_PLAN = 2`)
- `final_verification_report` (generated on completion or terminal stop)

---

## 2. Dependency Graph & Cycle Detection

- Before executing any step, `UnifiedTaskPlanner` validates all `depends_on` references and runs cycle detection across the directed dependency graph.
- Missing dependency IDs or cyclic edges cause the plan to be rejected before any tool executes, preventing deadlocks or partial side effects.
- Independent steps whose upstream dependencies are satisfied are scheduled in priority order.

---

## 3. Bounded Parallel Execution & Path-Conflict Serialization

Designed for the target 16 GB RAM CPU-only Intel Core i7-1185G7 laptop:

- **Read-Only Parallel Cap:** Independent read-only steps may run concurrently up to `max_parallel = 2`.
- **Resource-Aware Downgrade:** When available host RAM falls below `min_free_ram_for_parallel_mb` (reported via the live memory provider wired from `IntelligenceOrchestrator`), the scheduler automatically drops effective parallel workers to `1` to protect local LLM inference memory.
- **Conflicting-Path Serialization:** `paths_conflict()` detects identical paths as well as ancestor/descendant directory overlaps. Steps touching overlapping `target_paths`—and all mutating steps—are serialized strictly so concurrent tasks cannot race on the same files or directories.

---

## 4. Composite Request Decomposition & Duplicate Prevention

- **Multi-Part Requests:** Composite prompts decompose into ordered steps linking folder creation, project scaffolding, document creation, and verification without losing upstream output paths.
- **Duplicate Prevention:** Session action fingerprints persisted in `TaskCheckpointStore.session_fingerprints` prevent accidental repeated execution of already-completed mutating requests within the same session.
- **Replanning Without Repeating Completed Work:** `replan_failed_step()` appends safe recovery steps for a failed non-destructive step while preserving `completed` status on all previously finished steps so finished work is never repeated.

---

## 5. UI Visibility

In `src/components/CommandCenter/UnifiedAssistantTab.tsx`, users can inspect:

- Live free RAM and active parallel worker cap (`1` vs `2`).
- Dependency edges (`dep → step_id`) on each step.
- `parallel read-only` and retry-count badges.
- Potential failure points, recovery hints, and the **Replan & Recover** action button.
- Historical plans from the Checkpoint History drawer (`GET /api/ai/unified/history`).
