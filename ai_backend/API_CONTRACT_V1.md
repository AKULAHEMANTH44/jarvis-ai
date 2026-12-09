# JARVIS Central API Contract (v1)

Versioned REST + SSE contract served by `ai_backend/app.py` across `/api/v1/*`, `/api/ai/platform/*`, and OpenAI-compatible central gateway routes (`/health`, `/v1/*`).

---

## 1. Health & Readiness Endpoints

### `GET /api/ai/health` and `GET /api/v1/health` (Unauthenticated Service Liveness)
Used by Render `healthCheckPath`. Returns HTTP `200` immediately without blocking on model loading.
```json
{
  "ok": true,
  "service": "jarvis-local-ai-backend",
  "version": "1.0.0",
  "environment": "production",
  "autoload_status": "idle",
  "offline_independent": false,
  "model_loaded": false,
  "loaded_model_id": null
}
```

### `GET /health` (Unauthenticated Central Inference Readiness Probe)
Used by `CENTRAL_AI_ENDPOINT` health checks (`server/centralGateway.ts`).
- Returns **HTTP `200`** only when a central/GGUF model is loaded and verified ready:
```json
{
  "ok": true,
  "status": "ok",
  "model": "qwen2.5-3b-instruct",
  "version": "1.0.0",
  "model_loaded": true
}
```
- Returns **HTTP `503`** when no model is loaded (never fakes ready):
```json
{
  "ok": false,
  "status": "unavailable",
  "model_loaded": false,
  "autoload_status": "loading",
  "detail": "No central open-weight or GGUF model is loaded yet."
}
```

### `GET /api/ai/platform/status` and `GET /api/v1/platform/status`
Returns platform mode and central model availability (`READY` or `UNAVAILABLE`).

---

## 2. Authentication & User Sessions (`/api/v1/platform/auth/*` & `/api/ai/platform/auth/*`)

- `POST /api/v1/platform/auth/register` — `{ email, password, display_name?, device_label? }` -> `{ ok, token, session_id, expires_at, user }` (`user.role` is `"user"` or `"admin"` when listed in `JARVIS_ADMIN_EMAILS`).
- `POST /api/v1/platform/auth/login` — `{ email, password, device_label? }` -> `{ ok, token, session_id, expires_at, user }`.
- `POST /api/v1/platform/auth/logout` — Revokes current session token (`Authorization: Bearer <token>`).
- `POST /api/v1/platform/auth/revoke-all` — Revokes all active sessions for the authenticated user.
- `GET /api/v1/platform/auth/me` — Returns current user profile (`role`, `retention_days`, timestamps).
- `PATCH /api/v1/platform/auth/profile` — Updates `display_name` and `retention_days`.
- `POST /api/v1/platform/auth/password-reset/request` & `/confirm` — Single-use reset token invalidating prior sessions on completion.
- `POST /api/v1/platform/auth/delete-account` — Password-verified full account, DB cascade, and object storage purge.

Rate Limit: 30 requests / 60s per client IP on register, login, and password-reset endpoints (`429 RATE_LIMITED`).

---

## 3. Chat & SSE Inference

### Platform Authenticated Streaming (`POST /api/v1/platform/chat/stream`)
Headers: `Authorization: Bearer <user_session_token>`
Request: `{ message, conversation_id?, project_id?, max_tokens?, temperature? }`
SSE frames:
- `data: {"type":"meta","conversation_id":"conv_...","model":"..."}`
- `data: {"type":"token","token":"..."}`
- `data: {"type":"done","conversation_id":"conv_...","text":"..."}`
Returns `503 CENTRAL_MODEL_UNAVAILABLE` if no model is loaded.

### Service-to-Service Gateway (`POST /v1/chat/completions`, `GET /v1/models`)
Headers: `Authorization: Bearer <JARVIS_AI_AUTH_TOKEN or CENTRAL_AI_AUTH_TOKEN>` (fail-closed in production).
Request: `{ model?, messages: [{ role, content }], temperature?, max_tokens?, stream?: true }`
Response (when `stream=true`):
- `data: {"id":"chatcmpl-...","object":"chat.completion.chunk","created":...,"model":"...","choices":[{"index":0,"delta":{"content":"..."},"finish_reason":null}]}`
- `data: [DONE]`
Returns `503 MODEL_NOT_LOADED` if no model is loaded.

### Model Management & Cancellation (`Authorization: Bearer <JARVIS_AI_AUTH_TOKEN>`)
- `GET /api/ai/models`
- `POST /api/ai/models/load`
- `POST /api/ai/models/unload`
- `POST /api/ai/chat/cancel`

---

## 4. Conversations, Project-Isolated Memory, Tasks, Documents, Devices & RBAC

All `/api/v1/platform/*` (and `/api/ai/platform/*`) resource routes require `Authorization: Bearer <user_session_token>` and enforce `user_id` tenant ownership:
- **Conversations**: `GET/POST /conversations`, `GET/DELETE /conversations/{conversation_id}`
- **Memory (Explicit Save Only, Project Isolated)**: `GET/POST /memories`, `PATCH/DELETE /memories/{memory_id}`, `GET /memories/export`
- **Tasks**: `GET/POST /tasks`, `POST /tasks/{task_id}/approve`, `POST /tasks/{task_id}/cancel`
- **Documents**: `GET /documents`, `POST /documents/generate`, `GET /documents/{file_id}/download`, `DELETE /documents/{file_id}`
- **Devices**: `GET /devices`, `POST /devices/pair`, `POST /devices/verify`, `POST /devices/{device_id}/heartbeat`, `POST /devices/{device_id}/revoke`
- **Audit**: `GET /audit`
- **Admin RBAC (`role === "admin"`, else `403 ADMIN_REQUIRED`)**: `GET /admin/summary`, `GET /migrations`

---

## 5. Standard Error Contract

```json
{
  "detail": {
    "code": "CENTRAL_MODEL_UNAVAILABLE",
    "message": "Human-readable explanation without internal secrets or stack traces."
  }
}
```
Common HTTP statuses: `400 INVALID_REQUEST`, `401 AUTH_REQUIRED / AUTH_NOT_CONFIGURED`, `403 TENANT_FORBIDDEN / ADMIN_REQUIRED`, `404 NOT_FOUND`, `409 CONFLICT`, `413 PAYLOAD_TOO_LARGE`, `426 HTTPS_REQUIRED`, `429 RATE_LIMITED`, `503 CENTRAL_MODEL_UNAVAILABLE`.
