# JARVIS Phase 13 — Privacy & Security Report

**Static Scan Result:** `CLEAN` (zero unsafe execution, wildcard CORS, or raw HTML injection hits across `ai_backend/` and Phase 13 frontend files)

---

## 1. Verified Privacy & Safety Controls

- **Local-First by Default:** All personal memories, project profiles, conflicts, conversation summaries, and retrieval logs remain in local SQLite WAL (`ai_backend/data/jarvis_memory.db`). No cloud sync or external embedding/LLM calls are required.
- **Explicit User Approval Gate:** Creating persistent memories, updating corrections, resolving conflicts, and saving project profiles all require `user_approved=True`.
- **Credential & Secret Blocking (`contains_secret`):** Rejects storage of:
  - API key prefixes (`sk-`, `sk-ant-`, `gsk_`, `AIza`, `ghp_`, `github_pat_`, `glpat_`, `xox*-`, `AKIA`).
  - JWTs (`eyJ...`) and `Bearer ` authorization tokens.
  - PEM private key headers (`-----BEGIN ... PRIVATE KEY-----`).
  - Connection URIs containing embedded passwords (`scheme://user:pass@host`).
  - Explicit key-value credential assignments (`password`, `passcode`, `api_key`, `secret_key`, `private_key`, `access_token`, `refresh_token`, `auth_token`, `client_secret`).
- **Untrusted-Context Prompt Isolation:** Retrieved memories and rolling summaries are wrapped strictly inside `<untrusted_context>...</untrusted_context>` with `ANTI_INJECTION_GUARD` and `MEMORY_USAGE_GUARD`. Any embedded `<untrusted_context>`, `</untrusted_context>`, `<tool_call>`, `<task_plan>`, `<intent>`, or `<system>` delimiters are neutralized before reaching the local LLM.
- **Authenticated Loopback API:** All `/api/ai/memory-center/*` routes run behind FastAPI `require_auth` optional bearer token verification on `127.0.0.1` with explicit origin allowlists (no wildcard CORS).
- **Parameterized SQL:** Every SQLite query uses bound parameters.
- **Safe Export & Deletion:** `export_memories()` performs a second-pass secret redaction before serializing JSON, and `delete_memory()` removes the record plus associated pending conflicts immediately.
- **Safe UI Rendering:** `MemoryCenterTab.tsx` renders all stored memory values, summaries, queries, and project descriptions using standard React text bindings without raw HTML injection.

---

## 2. Residual Risks & Pending Live Checks

- Live FastAPI HTTP route authorization tests require `fastapi` and `httpx` installed on the local Windows machine.
- Adversarial prompt-injection resistance against a real quantized `.gguf` model remains pending until tested with live local weights.
