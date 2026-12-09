# PHASE 17 — CENTRAL AI INFERENCE REPORT

## 1. Central Inference Design
The central AI inference layer ensures that only project-owner infrastructure runs open-weight GGUF / local-hosted models while online users require zero local model downloads or cloud API keys:
- **Node Gateway**: `CentralAIGateway` in `server/centralGateway.ts`
- **Python Runtime Adapter**: `CentralInferenceRuntime` in `ai_backend/runtime/central_inference_runtime.py`, registered as `"central"` in `ModelManager` (`ai_backend/model_manager.py`).
- **Endpoint Validation**: Both implementations validate `http://` / `https://`, reject embedded URL credentials, and block link-local / cloud metadata addresses (`169.254.169.254`, `metadata.google.internal`).

## 2. Streaming, Concurrency, Timeouts & Cancellation
- **SSE Streaming**: `/api/platform/chat/stream` (Express) and `/api/ai/platform/chat/stream` (FastAPI) stream token deltas (`event.delta` / OpenAI-compatible `choices[0].delta.content`) back to the browser in real time.
- **Cancellation**: Client aborts trigger `AbortController` propagation cleanly in Node (`server/centralGateway.ts`) and `threading.Event` cancellation in Python (`CentralInferenceRuntime`).
- **Bounded Concurrency**: Node caps in-flight inference requests (`maxConcurrent`, returning `503 INFERENCE_QUEUE_FULL` when saturated); Python uses `threading.BoundedSemaphore` (`central_ai_max_concurrent`).
- **Context Window Control**: Conversation turn payloads sent to the model server are trimmed (`slice(-24)`) with only relevant user-approved project memories injected.

## 3. Honest Availability Reporting (Zero Fake Readiness)
- Health checks probe `/health` on `CENTRAL_AI_ENDPOINT` (or private `LOCAL_BRAIN_URL` fallback) with server-side credentials.
- When `CENTRAL_AI_ENDPOINT` is unset or unreachable, the backend explicitly reports `NOT_CONFIGURED` or `UNAVAILABLE` and returns HTTP `503 CENTRAL_MODEL_UNAVAILABLE` rather than fabricating responses or silently falling back to external commercial AI APIs.

## 4. Browser Privacy Guarantee
- `GET /api/platform/status` exposes only `{ status, modelId, runtime, detail, checkedAt }`.
- Internal endpoint URLs, hostnames, ports, and `CENTRAL_AI_AUTH_TOKEN` never leave the backend.

## 5. Verification Status
- Tested via real local HTTP mock model server SSE roundtrips in both `vitest` (`tests/phase17Platform.test.ts`) and Python `unittest` (`ai_backend/tests/test_phase17_platform.py`).
- Live external production GGUF model server inference tests are explicitly gated on `CENTRAL_AI_ENDPOINT` and were **skipped** in this sandbox because no external GGUF server is provisioned here.
