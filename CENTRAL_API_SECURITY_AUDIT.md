# Central API Security Audit (Render Deployment Preparation)

## 1. Authentication, Sessions & Device Security

- **Password Storage**: Per-user random 16-byte salt with `hashlib.scrypt(n=16384, r=8, p=1)` verified via constant-time `hmac.compare_digest`.
- **Session Tokens**: Server-generated CSPRNG tokens stored only as SHA-256 hashes (`sessions.token_hash`), bound to `expires_at` (`AUTH_TOKEN_TTL_SEC`) and `revoked` flags (`logout`, `revoke-all`, password reset, and account deletion invalidate tokens immediately).
- **Device Pairing & Anti-Replay**: Pairing uses time-limited verification codes, device tokens are SHA-256 hashed, heartbeats enforce single-use nonces (`device_nonces` table) plus optimistic version checks (`409 CONFLICT`), and devices can be revoked (`POST /devices/{device_id}/revoke`).
- **Fail-Closed Service Auth**: `require_auth` (`ai_backend/security.py` + `ai_backend/app.py`) requires `JARVIS_AI_AUTH_TOKEN` (or `CENTRAL_AI_AUTH_TOKEN`) whenever running in `production` or bound to `0.0.0.0`. Missing tokens return HTTP `401 AUTH_NOT_CONFIGURED` rather than silently permitting anonymous access.

## 2. Role-Based Authorization (RBAC)

- Added `role` column (`'user'` | `'admin'`) to `users` via migration `002_user_roles_and_indexes`.
- Accounts matching `JARVIS_ADMIN_EMAILS` are assigned `admin`; all other registrations default strictly to `user`.
- `require_admin` FastAPI dependency blocks non-admin requests to `/api/v1/platform/admin/summary` and `/api/v1/platform/migrations` with HTTP `403 ADMIN_REQUIRED`.

## 3. Transport, Payload, CORS & Header Hardening

- **CORS Allowlist**: Explicit origin list merged from `CORS_ORIGINS`, `JARVIS_ALLOWED_ORIGINS`, and `PUBLIC_APP_URL`; wildcard `*` and non-HTTP schemes are stripped cleanly.
- **HTTPS Proxy Guard**: When `JARVIS_REQUIRE_HTTPS=true` (default in `production`), requests carrying `x-forwarded-proto: http` on non-health routes are rejected with HTTP `426 HTTPS_REQUIRED`. Render's internal `/api/ai/health` and `/api/v1/health` probes remain accessible.
- **Request Size Limit**: Middleware rejects `Content-Length > JARVIS_MAX_REQUEST_BYTES` (default `2097152` bytes / 2 MB) with HTTP `413 PAYLOAD_TOO_LARGE`.
- **Security Headers**: Responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `X-XSS-Protection: 0`, and `Cache-Control: no-store` on `/auth/` routes.
- **Secret Redaction & SSRF Guard**: `redact_platform_secrets` & `redact_secrets` strip bearer tokens, API keys, and DSN passwords before audit persistence/logging. `CentralInferenceRuntime` blocks link-local metadata IPs (`169.254.169.254`).

## 4. Remaining Production Recommendations

- Generate cryptographically random 32+ byte strings for `JARVIS_AI_AUTH_TOKEN`, `CENTRAL_AI_AUTH_TOKEN`, and AI Studio `SESSION_SECRET` / `COOKIE_SIGNING_SECRET` (never reuse tokens across environments).
- For horizontal multi-instance deployments, move `SlidingWindowRateLimiter` to shared `REDIS_URL`.
