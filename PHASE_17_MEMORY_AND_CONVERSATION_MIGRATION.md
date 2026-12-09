# PHASE 17 — MEMORY AND CONVERSATION MIGRATION

## 1. Separation of Chat History vs. Persistent Memory
- **Conversations (`conversations`)**: Every user turn and assistant reply streamed through `/api/platform/chat/stream` is stored inside the user's isolated conversation record (`messages` array with timestamps).
- **Strict Non-Auto-Promotion Rule**: Raw chat transcripts are **never** automatically copied into long-term permanent memory (`user_memories`). Automated tests (`test_phase17_platform.py` and `phase17Platform.test.ts`) explicitly verify `memories.length === 0` after multi-turn chat streaming until the user saves an insight manually or clicks **Save to Memory**.

## 2. Explicit Opt-In Memory Lifecycle
- **Provenance Tracking**: Each memory stores `sourceType` (`explicit_user_save`, `explicit_chat_save`, `manual_entry`), optional `sourceConversationId`, `projectId`, `category`, `importance`, `createdAt`, `updatedAt`, and normalized `contentHash`.
- **Duplicate & Conflict Prevention**: Adding identical content within a `(userId, projectId, category)` scope detects the duplicate cleanly and updates only when `replaceExisting=true` is requested.
- **Full CRUD & Export**:
  - `GET /api/platform/memories?projectId=...&q=...` — project-isolated + keyword-ranked retrieval
  - `POST /api/platform/memories` — explicit save
  - `PATCH /api/platform/memories/:id` — edit memory content
  - `DELETE /api/platform/memories/:id` — permanently delete memory
  - `GET /api/platform/memories/export` — structured JSON download scoped to the authenticated user

## 3. Retention & Account Purge
- Users configure `retentionDays` in Account Settings (`PATCH /api/platform/auth/profile`), and account deletion (`POST /api/platform/auth/delete-account`) permanently purges both conversations and long-term memories.
- Phase 13 local SQLite `SupportingMemoryStore` remains intact for standalone local deployments.
