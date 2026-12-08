# JARVIS Phase 12 — Failure Recovery & Checkpoint Report

**Modules:** `ai_backend/core/checkpoint_store.py`, `ai_backend/core/reflection_engine.py`, `ai_backend/core/task_planner.py`  
**Status:** `VERIFIED IN ISOLATED TEMP WORKSPACES WITH REAL SQLITE WAL`

---

## 1. Execution Controls

`UnifiedTaskPlanner` supports full lifecycle control on multi-step plans:

- **Pause:** Halts dispatch of subsequent steps after the active step concludes and persists the paused snapshot.
- **Resume:** Continues only from pending/remaining steps; completed steps are never re-run.
- **Cancel:** Transitions remaining pending steps to `cancelled` and records a terminal checkpoint.
- **Rollback:** Preserves Phase 9 backup/rollback hooks for file operations created inside approved workspaces.
- **Timeout Handling:** Step execution respects bounded timeouts and transitions timed-out steps into structured failure reflection rather than stalling the backend.

---

## 2. Strict Retry Policy (Zero Auto-Retry for Risky Actions)

- Safe read-only or explicitly idempotent non-destructive steps may retry up to their configured retry cap.
- **`is_destructive_or_high_risk()` Guard:** Any step marked `HIGH` risk, destructive (delete/remove/uninstall/format), or overwrite-capable is **forced to `max_retries = 0`**.
- The system **never** auto-retries destructive, high-risk, or overwrite operations, and never elevates permissions automatically after a denial or failure.

---

## 3. Bounded Non-Destructive Replanning

When a non-destructive step fails:

1. `ReflectionEngine` records a `StepReflection` describing the failure and verifying whether recovery is safe.
2. `propose_recovery_steps()` constructs non-destructive remediation steps (never injecting destructive cleanup or bypassing approval).
3. `UnifiedTaskPlanner.replan_failed_step()` (also exposed via `POST /api/ai/unified/plans/{plan_id}/replan`) attaches the recovery steps while keeping all previously completed steps untouched.
4. **`MAX_REPLANS_PER_PLAN = 2`:** A plan can be replanned at most twice to prevent infinite retry/replan loops.

---

## 4. Atomic SQLite WAL Checkpointing & Restart Recovery

`TaskCheckpointStore` persists state in `ai_backend/data/jarvis_checkpoints.db`:

- **WAL Mode:** Enables reliable local crash recovery and concurrent read inspection without corrupting active writes.
- **Parameterized SQL:** Every read/write uses bound query parameters.
- **Secret Redaction:** Before writing JSON snapshots to disk, sensitive patterns (tokens, passwords, bearer headers, API-key-like strings) are redacted.
- **Backend Restart Recovery:** On startup (or via `recover_from_checkpoints()`), plans that were interrupted mid-flight (`running` / `executing` before shutdown) are recovered safely into an explicit resumable/interrupted state—**never** silently re-executing in-flight mutating steps without user awareness.

---

## 5. Verified Scenarios

| Test Case | Verified Behavior |
| --- | --- |
| `test_jkl_pause_cancel_and_no_destructive_auto_retry` | Pause, cancel, and forced `max_retries = 0` on destructive/high-risk/overwrite steps. |
| `test_no_checkpoint_persistence_and_backend_restart_recovery` | SQLite WAL persistence, reload on fresh planner instance, and safe restart recovery. |
| `test_scenario_5_recover_failed_non_destructive_without_repeating_completed` | End-to-end recovery of a failed non-destructive step with completed upstream step executed exactly once. |
| `test_scenario_6_pause_for_approval_reject_and_verify_safe` | Plan pauses for user approval, user rejects, target files remain untouched, and no hidden execution occurs. |
