# JARVIS — Free-Tier AI Readiness Report

## 1. Objective
Ensure the Render Free API Gateway starts cleanly inside 512 MB RAM without scanning for GGUF weights, downloading models, or silently calling external commercial AI providers, while reporting central AI unavailability honestly.

## 2. Gateway vs. Model Lifecycle Separation
- **Configuration (`render.yaml` & `ai_backend/config.py`)**:
  - `JARVIS_AI_RUNTIME=central`
  - `JARVIS_AUTOLOAD_MODEL=false`
  - `JARVIS_BACKGROUND_AUTOLOAD=false`
  - `CENTRAL_AI_ENDPOINT` / `JARVIS_INFERENCE_WORKER_ENDPOINT`: Unset (`""`) by default on Free Tier.
- **Startup Lifespan (`ai_backend/app.py`)**:
  - When `cfg.runtime == "central"` and `cfg.central_ai_endpoint` is empty, `app.state.autoload_status` is set directly to `"disabled_free_gateway"`.
  - No directory scan of `.gguf` files is executed on startup and no download or `llama_cpp` initialization occurs.

## 3. Honest Readiness & Health Semantics
| Endpoint | Gateway Alive? | Model Unconfigured / Unreachable | Model Worker Connected (`READY`) |
|---|---|---|---|
| `GET /api/ai/health` (Render health check) | HTTP `200` (`gateway_status: "ONLINE"`) | `ai_readiness: "MODEL_UNAVAILABLE"`, `model_loaded: false` | `ai_readiness: "READY"`, `model_loaded: true` |
| `GET /health` (Central worker probe) | HTTP `503` when no model | HTTP `503` (`code: "MODEL_UNAVAILABLE"`, `status: "MODEL_UNAVAILABLE"`) | HTTP `200` (`status: "READY"`) |
| `GET /api/v1/platform/status` & `GET /api/platform/status` | HTTP `200` | `centralModel.status: "MODEL_UNAVAILABLE"` or `"NOT_CONFIGURED"` | `centralModel.status: "READY"` |
| `POST /api/v1/platform/chat/stream` & `POST /api/platform/chat/stream` | Gate check | HTTP `503` (`code: "MODEL_UNAVAILABLE"`) | Streams SSE response |

## 4. Zero External AI Fallback Guarantee
The Python AI Gateway and Node `/api/platform/*` gateway never route central platform inference requests to external commercial cloud AI providers when `CENTRAL_AI_ENDPOINT` is missing or offline. Live inference remains **UNVERIFIED** on the free gateway until an operator deploys and connects a dedicated self-hosted inference worker.
