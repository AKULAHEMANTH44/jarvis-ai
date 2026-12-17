# JARVIS — Free-Tier Security Report

## 1. Boundary & Credential Isolation
- **Gateway vs. Worker Endpoints**:
  - Client apps / Node BFF connect only to the public Render Gateway URL.
  - Private inference worker URLs (`JARVIS_INFERENCE_WORKER_ENDPOINT` / `CENTRAL_AI_ENDPOINT`) and `CENTRAL_AI_AUTH_TOKEN` are strictly server-side environment variables and are never serialized in `/status` or `/health` responses.
- **No Browser-Side Secrets**:
  - `JARVIS_AI_AUTH_TOKEN` and `CENTRAL_AI_AUTH_TOKEN` never appear in `VITE_*` variables or browser bundles (`tests/phase17Platform.test.ts` asserts `.env.example` contains zero secrets under `VITE_*`).
  - User session bearer tokens on the frontend (`src/services/platformClient.ts`) remain strictly in JavaScript memory (`localStorage` and `sessionStorage` are never used).

## 2. Production HTTP Hardening (`ai_backend/app.py` & `server/platformRoutes.ts`)
- **Fail-Closed Internal Auth (`ai_backend/security.py`)**:
  - In `production` mode (`JARVIS_ENV=production` / `RENDER=true`), missing or empty `JARVIS_AI_AUTH_TOKEN` fails closed (`401 AUTH_NOT_CONFIGURED`). Missing or invalid bearer headers return `401 UNAUTHORIZED`.
- **Non-Wildcard CORS Allowlisting**:
  - Wildcard `*` origins are stripped automatically by `_env_origins` (`ai_backend/config.py`) and `parseOrigins` (`server/config.ts`). Operators set explicit `PUBLIC_APP_URL` and `CORS_ORIGINS` only after verifying their deployed frontend URL.
- **HTTPS & Security Headers**:
  - `JARVIS_REQUIRE_HTTPS=true` rejects forwarded plain HTTP (`x-forwarded-proto: http` -> `426 HTTPS_REQUIRED`) on all non-health routes while leaving `/api/ai/health` and `/api/v1/health` accessible for Render's internal health prober.
  - Responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on `/auth/` routes.
- **Payload Limits, Rate Limiting & RBAC**:
  - Request sizes exceeding `JARVIS_MAX_REQUEST_BYTES` (`2097152` bytes) return `413 PAYLOAD_TOO_LARGE`.
  - Per-user multi-tenant isolation, `scrypt` password hashing, SHA-256 session tokens with revocation, RBAC admin endpoints (`/api/v1/platform/admin/summary`), sliding-window rate limits, path traversal confinement in `UserObjectStorage`, and secret redaction remain active.

## 3. Verified Security Checks
- `test_strict_bearer_auth_fails_closed_when_empty_in_production`: **PASSED**
- `test_auth_boundaries_missing_and_invalid_credentials`: **PASSED**
- `test_endpoint_separation_and_self_reference_prevention`: **PASSED**
- `test_config_strips_wildcard_cors_origin`: **PASSED**
- `test_render_deployment_files_consistency_and_no_secrets`: **PASSED**
- FastAPI `TestClient` integration tests in `test_render_deployment.py`: **SKIPPED** in sandbox (missing `fastapi`/`httpx` Python packages); require verification in a full Python environment or Render build container.
