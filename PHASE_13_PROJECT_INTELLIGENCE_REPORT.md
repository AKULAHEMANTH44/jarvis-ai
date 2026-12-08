# JARVIS Phase 13 — Project Intelligence Report

**Table:** `projects` + `memories.project_id` (`ai_backend/core/memory_store.py`)  
**API:** `/api/ai/memory-center/projects`  
**UI:** Command Center → AI Core → Memory Center → `Projects`

---

## 1. Isolated Project Memory Spaces

Each project receives its own validated `project_id` (`^[a-z0-9][a-z0-9_-]{0,63}$`) with structured fields capturing:

- **Name & Workspace Path** (`name`, `workspace_path`)
- **Objective** (`objective`)
- **Architecture & Technology Stack** (`architecture`, `tech_stack`)
- **Current Implementation Status** (`status`)
- **Previous Decisions** (`decisions`)
- **Known Bugs & Limitations** (`known_bugs`)
- **Pending Work** (`pending_work`)
- **Verified Milestones** (`verified_milestones`)
- **Live Active Memory Count** (`memory_count`)

All text and list fields pass through `contains_secret()` before saving so credentials can never enter project profiles.

---

## 2. Strict Project Isolation Guarantee

1. **Database Query Scoping:** When `project_id` is provided to `list_memories()`, `retrieve()`, or `export_memories()`, SQL filters restrict results strictly to `project_id = ?` (and optionally `OR project_id IS NULL` only when `include_global_preferences=True`).
2. **Defensive Retrieval Guard:** `MemoryRetrievalEngine.retrieve()` independently skips any candidate whose `project_id` is non-null and does not match the requested `project_id`.
3. **LLM Prompt Header:** When chatting or planning with a `project_id`, `MemoryRetrievalEngine` prepends a concise `[active_project:<id>]` header inside `<untrusted_context>` and omits all other projects' memories.
4. **Verified Isolation:** Confirmed in `test_b_strict_project_isolation` (`AlphaVault` vs `BetaStore`): querying and running a turn scoped to `alpha-vault` never leaks `BetaStore` records into retrieval results or system prompts.
