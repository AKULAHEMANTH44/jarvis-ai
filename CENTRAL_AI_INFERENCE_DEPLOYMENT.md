# Central AI Inference Deployment & Model Autoload (Final Configuration)

## 1. Central Runtime Model Autoload & GGUF Bypass

- When `JARVIS_AI_RUNTIME=central` (or `JARVIS_AUTOLOAD_MODEL=true` in central mode), the Render gateway delegates inference entirely to `CentralInferenceRuntime` pointing to `JARVIS_INFERENCE_WORKER_ENDPOINT` (or `CENTRAL_AI_ENDPOINT`).
- **No Local GGUF Required**: The Render gateway successfully boots and attaches the central model state (`cfg.central_ai_model`) without requiring or searching for local `.gguf` quantization files inside `JARVIS_MODELS_DIR`.

---

## 2. Independent Health Probes (Gateway Liveness vs Inference Readiness)

To prevent container restarts during inference worker maintenance or restarts:
1. **Gateway Liveness (`GET /api/ai/health` & `GET /api/v1/health`)**:
   - Returns HTTP `200 OK` confirming the FastAPI gateway app, database connection, and schema migrations are online and operational. Does not block on inference worker connectivity.
2. **Inference Worker Readiness (`GET /health`)**:
   - Explicitly probes the self-hosted inference worker via `CentralInferenceRuntime.check_availability()`.
   - Returns HTTP `200 OK` when the inference worker is online and verified ready.
   - Returns HTTP `503 Service Unavailable` when the inference worker is offline or starting up, ensuring `server/centralGateway.ts` never falsely reports `"READY"`.

---

## 3. Authentication Boundaries

- Gateway requests from Google AI Studio BFF require `Authorization: Bearer <CENTRAL_AI_AUTH_TOKEN>`.
- Requests from Render gateway to the private inference worker attach `Authorization: Bearer <CENTRAL_AI_AUTH_TOKEN>`.
- Missing (`401 AUTH_NOT_CONFIGURED`) or invalid (`401 UNAUTHORIZED`) tokens fail closed instantly.
