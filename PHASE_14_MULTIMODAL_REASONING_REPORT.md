# JARVIS Phase 14 — Multimodal Reasoning Report

**Module:** `ai_backend/multimodal/coordinator.py` (`MultimodalCoordinator`)

---

## 1. Unified Pipeline

`MultimodalCoordinator.reason()` combines:
1. **Typed or Spoken Input:** If audio is supplied, transcribes locally via `LocalVoiceEngine` (enforcing microphone permission and RMS noise gating).
2. **Visual Input (Upload / Screenshot / Camera Frame):** Validates and analyzes locally via `LocalVisionEngine`. If vision fails, stops immediately and returns the honest failure payload without pretending the image was analyzed.
3. **Session Visual Association:** Associates up to 6 recent compact visual summaries per `session_id` (in-memory only, clearable via `/api/ai/multimodal/cleanup`).
4. **Project-Isolated Memory Integration:** Queries the existing Phase 13 `MemoryRetrievalEngine` (`orchestrator.memory_retrieval.retrieve(...)`) using the question + extracted OCR text snippet while strictly respecting `project_id` isolation.
5. **Local LLM Reasoning:** Invokes the existing Phase 10 `ModelManager` (`LOCAL_ONLY`). If no GGUF model is loaded, returns `LOCAL_LLM_NOT_LOADED` alongside the prepared local context with `cloud_fallback_used: False`.
6. **Optional Spoken Output:** When `speak_response=True`, synthesizes the generated reply locally via `LocalVoiceEngine`.

---

## 2. Uncertainty & Injection Guardrails

- All OCR text, object labels, VLM observations, and retrieved project memories are wrapped in `[untrusted_context]...[/untrusted_context]` blocks with delimiter breakout tokens neutralized (`[/untrusted_context]` -> `[/untrusted-context]`).
- When visual evidence is `metadata_only` or lacks a VLM, an explicit `UNCERTAINTY GUARDRAIL` block instructs the local LLM not to fabricate unseen visual details.
- Every response includes explicit provenance flags: `provider_mode: "LOCAL_ONLY"`, `local_only: True`, `cloud_fallback_used: False`, `generated_by_local_model`.
