# JARVIS Phase 13 — Retrieval Report

**Module:** `ai_backend/core/memory_intelligence.py` (`LocalEmbeddingProvider`, `MemoryRetrievalEngine`)  
**Audit Table:** `retrieval_audit` (`GET /api/ai/memory-center/retrievals`)

---

## 1. Retrieval Strategy & Zero External APIs

- **Local Embedding Support (`LocalEmbeddingProvider`):** Accepts any offline local embedding callable (e.g., a local `llama.cpp` embedding model or offline-cached model). Zero external embedding APIs are ever called, and no models are downloaded automatically.
- **Honest Mode Reporting:** When no local embedding provider is attached, `embedding_provider.mode` reports `keyword_only` and `strategy` reports `keyword_recency_importance`. When local vectors are present, `mode` reports `local_semantic_hybrid` and `strategy` reports `hybrid_semantic_keyword`.

---

## 2. Scoring Formula

- **Tokenization:** Lowercase alphanumeric splitting (`[a-z0-9]{2,}`), so snake_case memory keys such as `quantum_course`, `editor_font`, and `storage_engine` match natural-language queries cleanly.
- **Keyword Mode:** `0.60 * keyword + 0.24 * importance + 0.16 * recency + project_boost`
- **Hybrid Semantic Mode:** `0.45 * cosine_similarity + 0.25 * keyword + 0.18 * importance + 0.12 * recency + project_boost`
- **Recency Decay:** Exponential half-life (`recency_half_life_days = 30.0`).
- **Project Specificity Boost:** `+0.12` when a record matches the active `project_id`.
- **Irrelevant Filtering:** Entries with zero keyword overlap (and semantic cosine similarity `< 0.25` when embeddings are active) are excluded when a concrete query is supplied.

---

## 3. Token-Budget-Aware Context Assembly

- Uses a fast CPU-friendly estimate (`~4 chars/token`, `estimate_tokens()`).
- In `IntelligenceOrchestrator._prepare_prompt()`, memory context is automatically bounded to `max(128, min(640, (n_ctx - max_tokens) // 4))` unless overridden by `memory_token_budget`, preventing memories from crowding out conversation history or completion tokens on quantized local models.
- Every retrieval records a secret-redacted audit entry (`query`, `project_id`, `strategy`, `returned_ids`, `token_budget`, `tokens_used`, `created_at`) visible in the Command Center **Retrieval History** view.

---

## 4. Explicit Provenance Flags & Deterministic Summarization

- **Retrieval Provenance:** `MemoryRetrievalEngine.retrieve()` explicitly returns:
  - `retrieval_source: "sqlite_local_memory"`
  - `generated_by_local_model: False`
  - `cloud_fallback_used: False`
- **Deterministic Memory Summarization:** `MemoryRetrievalEngine.summarize_memories(project_id=None, limit=20, max_chars=900)` (exposed via `GET /api/ai/memory-center/summarize`) builds a bounded, deterministic digest of stored memories without calling any LLM. It explicitly sets `source: "deterministic_summary"`, `generated_by_local_model: False`, and `cloud_fallback_used: False` so callers never mistake SQLite memory summaries for local LLM output.

