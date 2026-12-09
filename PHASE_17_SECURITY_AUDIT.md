# PHASE 17 — SECURITY AUDIT

## 1. Threat Model & Implemented Controls
| Threat Vector | Mitigation Implemented | Verified In |
|---|---|---|
| Credential exposure in browser JS (`VITE_*`) | All central endpoints & secrets stay server-side (`server/config.ts`, `.env.example`); zero `VITE_*` secrets | `tests/phase17Platform.test.ts` |
| SSRF against cloud metadata services | `CENTRAL_AI_ENDPOINT` validator blocks link-local IPs, `169.254.169.254`, `metadata.google.internal`, and embedded URL credentials | `server/config.ts`, `ai_backend/runtime/central_inference_runtime.py` |
| Weak password storage | `scrypt` (`N=16384, r=8, p=1`, 16B random salt) + constant-time `timingSafeEqual` / `hmac.compare_digest` | `server/platformStore.ts`, `ai_backend/platform/store.py` |
| Long-lived / stolen browser storage tokens | Session bearer tokens held strictly in JS memory (`src/services/platformClient.ts`); hashed via SHA-256 server-side with TTL & revocation | `tests/phase17Platform.test.ts`, `test_phase17_platform.py` |
| Cross-tenant data / document access | `userId` derived solely from verified server session; strict ownership checks (`403 TENANT_FORBIDDEN`) across chats, memories, tasks, files, devices | `tests/phase17Platform.test.ts`, `test_phase17_platform.py` |
| Path traversal in user object storage | Explicit rejection of `..`, `/`, `\` in filenames + `path.resolve()` prefix check with trailing `path.sep` | `server/platformStore.ts`, `ai_backend/platform/store.py` |
| Cross-origin & CSRF attacks | Non-wildcard CORS allowlist + `X-Requested-With` CSRF guard for cookie-authenticated mutations | `server/platformRoutes.ts` (`tests/phase17Platform.test.ts`) |
| Brute-force & inference abuse | `SlidingWindowRateLimiter` on `/auth/*` and `/chat/stream` returning `429 RATE_LIMITED` | `ai_backend/platform/store.py`, `server/platformRoutes.ts` |
| Secret leakage in audit logs | `redactPlatformSecrets` scrubs Bearer headers, `gsk_`, `AIza`, `sk-`, `jvp_`, `jvr_`, and DB URI passwords | `tests/phase17Platform.test.ts`, `test_phase17_platform.py` |
| Companion device replay attacks | Per-user/device nonce log rejecting duplicate nonces (`401`) and version sync conflicts (`409`) | `test_phase17_platform.py` |

## 2. Production Hardening Notes
- Set explicit strong values (`>= 32` random bytes) for `SESSION_SECRET`, `COOKIE_SIGNING_SECRET`, and `CENTRAL_AI_AUTH_TOKEN` before public deployment.
- Restrict `CORS_ORIGINS` and `PUBLIC_APP_URL` strictly to deployed HTTPS origins.
- Mount PostgreSQL (`DATABASE_URL=postgresql://...`) and persistent encrypted volume storage for `OBJECT_STORAGE_DIR` in scaled multi-replica deployments (see `PHASE_17_DEPLOYMENT_READINESS.md`).
