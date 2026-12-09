# Google AI Studio to Render Backend Connection Guide (Final Configuration)

## 1. Endpoint Separation & Unambiguous Naming

To prevent routing loops or configuration confusion, the architecture strictly distinguishes two separate endpoints:

1. **Google AI Studio App Gateway Target (`CENTRAL_AI_ENDPOINT` in Node BFF / Google AI Studio)**:
   - Points to the **Render Gateway URL** (e.g., `https://jarvis-central-backend.onrender.com`).
   - Configured strictly server-side in Google AI Studio (`server/config.ts`). **Never** exposed to the browser via `VITE_*`.
2. **Render Gateway Inference Worker Endpoint (`JARVIS_INFERENCE_WORKER_ENDPOINT` / `CENTRAL_AI_ENDPOINT` in Python Backend)**:
   - Points to the **Private Inference Worker URL** (e.g., `https://private-llama-worker.internal` or a dedicated GPU cluster running `llama-server`).
   - Configured strictly server-side on Render (`ai_backend/config.py`).
   - **Rule**: The Render gateway must never point its inference worker endpoint back to itself.

---

## 2. Authentication Boundaries & Request Tracing

- **Frontend Request Path**:
  `Browser (React Frontend)` -> `Google AI Studio BFF (`server.ts`)` -> `Render Gateway (`ai_backend/app.py`)` -> `Inference Worker`.
- **Credential Segregation**:
  - **Frontend-to-Gateway Auth**: User session tokens (`Authorization: Bearer <user_token>`) issued by the Render Platform store (`/api/v1/platform/auth/login`) or managed via server-side BFF.
  - **Gateway-to-Inference Auth**: Server-side service tokens (`JARVIS_AI_AUTH_TOKEN` / `CENTRAL_AI_AUTH_TOKEN`) used between Google AI Studio BFF and Render Gateway, and between Render Gateway and the private Inference Worker.
  - **Security Guarantee**: Bearer tokens are **never** exposed in browser bundles, frontend environment variables, or client-side JavaScript. Missing or invalid tokens fail closed with HTTP `401 UNAUTHORIZED`.

---

## 3. Exact Server-Side Environment Variables for Google AI Studio

| Variable | Visibility | Exact Value / Format | Notes |
| --- | --- | --- | --- |
| `PUBLIC_APP_URL` | Server-side public origin | `https://ais-pre-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app` | Shared App URL (use `ais-dev-...` for dev preview). No trailing slash. |
| `CORS_ORIGINS` | Server-side origin list | `https://ais-dev-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app,https://ais-pre-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app` | Comma-separated allowed HTTPS origins. Zero wildcard `*`. |
| `CENTRAL_AI_ENDPOINT` | Server-side Render Gateway URL | `https://<your-render-service-name>.onrender.com` | Base URL of the Render-deployed FastAPI gateway (without `/v1` or `/api/ai`). |
| `CENTRAL_AI_MODEL` | Server-side model identifier | `qwen2.5-3b-instruct` | Must match active model ID on the central inference worker. |
| `CENTRAL_AI_TIMEOUT_MS` | Server-side numeric config | `60000` | Timeout in milliseconds (3000–300000). |
| `CENTRAL_AI_AUTH_TOKEN` | **Secret** (server-side only) | `<strong-random-32+-char-secret>` | Matches `JARVIS_AI_AUTH_TOKEN` on Render. |
