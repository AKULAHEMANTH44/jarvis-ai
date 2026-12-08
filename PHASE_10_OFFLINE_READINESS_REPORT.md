# JARVIS — Phase 10 Offline Readiness Report

## 1. Zero Mandatory Cloud Dependencies
The Phase 10 local AI brain operates without any external AI credentials or hosted inference:
- `GEMINI_API_KEY`: **Not required**
- `OPENAI_API_KEY`: **Not required**
- `GROQ_API_KEY`: **Not required**
- `ANTHROPIC_API_KEY`: **Not required**
- External AI authentication / paid subscriptions: **Not required**
- Internet connectivity during inference: **Not required** (once Python dependencies and a local `.gguf` file are installed on disk)

Verified via `test_mn_offline_and_missing_api_keys`: stripping all external AI environment variables leaves `IntelligenceOrchestrator` fully operational with `cloud_fallback_used: false` and `generated_by_local_model: true`.

## 2. No Silent Cloud Fallback
- `contextualAI.ts`: When `provider === 'LOCAL_LLM'`, requests go exclusively to `localBrainClient.ts` (`http://127.0.0.1:8765/api/ai/brain/*`) and report `fallbackTriggered: false`. If the local backend is offline or no model is loaded, the UI surfaces an explicit offline error rather than silently rerouting to Gemini or Groq.
- `ai_backend/security.py`: Loopback validation rejects non-local hosts for local server URLs.
- Existing `BACKEND` / `AUTO` mode in `contextualAI.ts` remains preserved only for explicit backwards compatibility with legacy tests and optional user-selected cloud mode; it is never silently invoked by the Local Brain path.

## 3. Honest Local State Disclosure
| Condition | Mode Reported | User Experience |
|---|---|---|
| Backend unreachable | Frontend offline error | Clear message telling the user to start `ai_backend/start_windows.bat`. |
| No `.gguf` file in `ai_backend/models/` | `LOCAL_MODEL_NOT_INSTALLED` | Shows manual installation steps; does not generate fake templated replies. |
| `.gguf` present, not loaded | `LOCAL_MODEL_UNAVAILABLE` | Prompts user to pick a model and click **Load Model**. |
| Model loading into RAM | `LOCAL_MODEL_LOADING` | Shows loading spinner and prevents conflicting concurrent loads. |
| Model loaded & healthy | `LOCAL_MODEL_READY` | Enables streaming chat, memory retrieval, and permission-gated tool proposals. |
| Load/inference error | `LOCAL_MODEL_ERROR` | Displays sanitized error reason with zero fabricated output. |

## 4. Local Data Residency
- Persistent memories reside solely in local SQLite (`ai_backend/data/jarvis_memory.db`, WAL mode, gitignored).
- Memory creation rejects detected secrets/tokens and requires explicit user approval (`user_approved=True`).
- Conversation context stays in local process memory and is trimmed cleanly with rolling summaries when approaching `n_ctx`.

## 5. Remaining Offline Setup Steps on Target Windows Laptop
1. Install Python dependencies while online once (or from offline wheels): `fastapi`, `uvicorn`, `pydantic`, `llama-cpp-python`.
2. Place a user-approved quantized `.gguf` file inside `ai_backend/models/`.
3. Disconnect from the internet (airplane mode / Wi-Fi off) and run `ai_backend/start_windows.bat` + frontend to confirm end-to-end air-gapped operation.
