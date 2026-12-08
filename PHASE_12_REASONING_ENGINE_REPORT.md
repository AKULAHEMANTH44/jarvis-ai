# JARVIS Phase 12 — Reasoning Engine Report

**Module:** `ai_backend/core/request_understanding.py`, `ai_backend/core/reflection_engine.py`, `ai_backend/core/intelligence_orchestrator.py`  
**Status:** `VERIFIED WITH MOCK REASONING RUNTIME — REAL GGUF VERIFICATION PENDING`

---

## 1. Deep Request Understanding (`StructuredIntent`)

Every user request enters `RequestUnderstandingEngine` before planning or tool invocation. The engine produces a structured 9-part analysis:

1. **Actual Objective:** Concise normalized goal statement.
2. **Required Outputs:** Explicit artifacts or results expected (files, folders, projects, reports, summaries).
3. **Constraints & Preferences:** User-stated limits, formats, naming rules, or safety preferences.
4. **Target Device & Workspace:** Explicit destination path or device scope (never fabricated when missing).
5. **Required Tools & Agents:** Only registered tool IDs present in `UnifiedToolRegistry` and valid role IDs from `AgentCoordinator`.
6. **Dependencies:** Ordering constraints between sub-tasks in multi-part requests.
7. **Missing Information:** Concrete list of unspecified required values paired with concise clarification questions.
8. **Potential Risks:** Overwrite, deletion, external launch, system mutation, or large-batch indicators.
9. **Actions Requiring Approval:** Explicit actions that must pause for user confirmation through `DevicePermissionManager`.

---

## 2. Local LLM Integration & Honest Source Labeling

- When a local GGUF model is loaded, `IntelligenceOrchestrator._analyze_intent_with_local_llm()` requests a structured `<intent>...</intent>` payload from the local runtime.
- **Hallucination Filtering:** Any tool ID emitted by the model that does not exist in `UnifiedToolRegistry` is stripped before planning so unavailable or invented tools cannot enter execution.
- **No Hidden Chain-of-Thought Leakage:** Internal reasoning delimiters are never exposed raw as final user prose; only concise structured summaries, plans, clarifications, and verification reports are returned.
- **Honest Offline Fallback:** When no GGUF model is loaded or the model output cannot be parsed into a valid structured intent, the engine records the source honestly as `deterministic_offline` rather than pretending a rule-based fallback is LLM reasoning.

---

## 3. Multi-Part Requests, Follow-Up Corrections & Clarifications

- **Multi-Part Splitting:** Composite requests (e.g., creating a project folder, scaffolding a Python app, and generating documentation in one prompt) are captured as linked objectives and ordered dependencies.
- **Follow-Up Corrections:** Pending clarifications are stored in `TaskCheckpointStore.pending_clarifications` by session, allowing users to supply a missing path, adjust a filename, or modify constraints on the next turn without restating the entire task.
- **Non-Fabrication Rule:** If an essential target folder or parameter is absent, the engine surfaces a concise clarification question instead of guessing personal directories or inventing user preferences.

---

## 4. Reflection Engine (`ReflectionEngine`)

After each step (or failure), `ReflectionEngine` records a `StepReflection` capturing:

- Outcome status (`completed`, `failed`, `blocked_approval`, `skipped`, `cancelled`).
- Verification check results against the step's `verification_criteria`.
- Whether the failure is safely recoverable without destructive side effects.
- Structured recovery hint for the user or bounded replanner.

At plan completion, `build_final_verification_report()` summarizes executed steps, verified outputs, skipped/failed items, approval outcomes, and replan count.

---

## 5. Honest Verification Status

- **Automated Mock Verification:** Passed via `MockReasoningRuntime` in `ai_backend/tests/test_phase12_autonomous_coordination.py` (including `<intent>` parsing, unregistered-tool stripping, multi-part requests, follow-up correction merging, missing-folder clarification, and unavailable-tool handling).
- **Real GGUF Verification:** **PENDING.** `ai_backend/tests/test_phase12_real_model.py` was cleanly skipped because `llama-cpp-python` and local `.gguf` weights are not present in this sandbox. Real-model instruction following, JSON/XML formatting accuracy, and latency on Intel Core i7-1185G7 CPU remain to be verified once a user-approved model is installed locally.
