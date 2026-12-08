# JARVIS Phase 13 — Memory Engine Report

**Modules:** `ai_backend/core/memory_store.py`, `ai_backend/core/memory_intelligence.py`  
**Storage:** Local SQLite WAL (`ai_backend/data/jarvis_memory.db`)

---

## 1. Persistent Personal Memory Categories

`SupportingMemoryStore` supports structured, user-approved retention across:

- `preference` — user-approved preferences and habits.
- `project` / `architecture` — project facts and technical design notes.
- `completed_task` / `milestone` — verified completed tasks and milestones.
- `decision` / `constraint` — engineering choices and hard rules.
- `conversation_summary` — compact summaries of long or trimmed chats.
- `goal` / `unfinished_work` — ongoing goals and pending items.
- `bug` — known defects and limitations.
- `general` — miscellaneous approved notes.

Every write requires `user_approved=True`; unapproved writes raise `ValueError`.

---

## 2. Memory Lifecycle Operations

| Operation | Implementation | Behavior |
| --- | --- | --- |
| **Create** | `save_memory(...)` | Validates approval, rejects secrets, computes SHA-256 `content_hash`, detects exact duplicates, checks conflicts. |
| **Exact Deduplication** | `save_memory(...)` | Normalized duplicate `(project_id, category, key, value)` refreshes existing row (`deduplicated=True`) without duplicating records. |
| **Near-Duplicate Consolidation** | `MemoryLifecycleManager.consolidate_duplicates()` | Finds Jaccard/exact clusters within the same scope & category; marks lower-ranked duplicates `superseded` linked via `supersedes_id` (non-destructive). |
| **Conflict Detection** | `MemoryConflictError` + `memory_conflicts` | When an active memory with `importance >= 0.7` (or `strict_conflict=True`) already exists with a different value and `confirm_overwrite=False`, leaves existing record untouched and records a pending conflict. |
| **Conflict Resolution** | `resolve_conflict(...)` | Requires explicit `user_approved=True`; supports `keep_existing`, `accept_proposed`, or `merge`. |
| **User-Confirmed Correction** | `update_memory_correction(...)` | Requires `user_approved=True`, re-checks secret filter, updates `content_hash`, tags source as `user_corrected`. |
| **Outdated Detection** | `detect_outdated_memories(stale_days=90.0)` | Identifies active records whose `updated_at` and `last_accessed_at` precede the cutoff; optionally flags status `outdated` without deleting. |
| **Expiration Policies** | `apply_expiration_policies()` | Marks records where `expires_at <= now` as `expired`; expired rows are excluded from active retrieval automatically. |
| **Archive** | `archive_memory(memory_id, user_approved=True)` | Non-destructively moves a memory to `archived` status (`POST /api/ai/memory-center/memories/{memory_id}/archive`), excluding it from active retrieval while keeping it inspectable. |
| **Restore** | `restore_memory(memory_id, user_approved=True)` | Restores an `archived` memory back to `active` status (`POST /api/ai/memory-center/memories/{memory_id}/restore`). |
| **Safe Deletion** | `delete_memory(memory_id)` | Permanently deletes the record and any pending conflicts referencing it. |

---

## 3. Cross-Session Rolling Summaries & Task Continuity

- When `IntelligenceOrchestrator._prepare_prompt()` trims older turns from a session's context window, it persists the secret-redacted rolling summary into `conversation_summaries`.
- `CrossSessionContinuityManager` inspects persisted Phase 12 checkpoints in `jarvis_checkpoints.db` to surface:
  - Unfinished plans (`planned`, `running`, `executing`, `paused`, `interrupted`, `awaiting_approval`, `failed`).
  - Completed step IDs (`skip_completed_ids`) that must **not** be repeated.
  - Remaining steps and whether any are sensitive, high-risk, or approval-gated (`requires_confirmation_before_resume=True`).
