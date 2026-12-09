# JARVIS Online Deployment Checklist

## 1. Pre-Deployment Verification (Complete in Repository)

- [x] FastAPI reads `$PORT`, binds `0.0.0.0` in production, and preserves `127.0.0.1` locally.
- [x] Non-blocking background autoload avoids delaying `/api/ai/health`.
- [x] `/health` honestly returns `503` until a central/GGUF model is ready; `/api/ai/health` provides liveness `200`.
- [x] `require_auth` fails closed (`401 AUTH_NOT_CONFIGURED`) if `JARVIS_AI_AUTH_TOKEN` is missing in production.
- [x] Non-wildcard CORS (`CORS_ORIGINS`), payload size limits (`413`), proxy HTTPS guard (`426`), and security headers enabled.
- [x] RBAC (`user` vs `admin`) and non-destructive forward `schema_migrations` added to `TenantPlatformStore`.
- [x] `render.yaml`, `Dockerfile.render`, `ai_backend/requirements-render.txt`, and `ai_backend/API_CONTRACT_V1.md` added with zero committed secrets.

## 2. Manual Steps in Render Dashboard

- [ ] Connect the GitHub repository in Render (**New -> Blueprint** using `render.yaml`, or **New -> Web Service** with Root Directory `.`).
- [ ] Attach the **Persistent Disk** mounted at `/var/data` (`5 GB` minimum) or provision Render PostgreSQL + set `DATABASE_URL`.
- [ ] Generate and set secret environment variables in Render (`sync: false` entries):
  - `JARVIS_AI_AUTH_TOKEN` (32+ char random secret)
  - `CENTRAL_AI_AUTH_TOKEN` (if inference worker requires auth)
  - `CENTRAL_AI_ENDPOINT` (HTTPS URL of your running self-hosted GGUF / `llama-server` node)
  - `PUBLIC_APP_URL` (`https://ais-pre-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app`)
  - `CORS_ORIGINS` (`https://ais-dev-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app,https://ais-pre-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app`)
  - `JARVIS_ADMIN_EMAILS` (comma-separated operator email addresses)
- [ ] Trigger deploy and verify `GET https://<render-url>/api/ai/health` returns HTTP `200`.
- [ ] Start your central inference worker (`llama-server`), verify `GET https://<render-url>/health` returns HTTP `200` (if co-located) or `CENTRAL_AI_ENDPOINT/health` returns `200`.

## 3. Manual Steps in Google AI Studio

- [ ] Add the 5 server-side env vars + `CENTRAL_AI_AUTH_TOKEN` + `SESSION_SECRET` / `COOKIE_SIGNING_SECRET` (see `GOOGLE_AI_STUDIO_CONNECTION_GUIDE.md`).
- [ ] Verify sign-up, login, chat streaming, memory creation/project isolation, document export/download, and device pairing from laptop and phone browsers.
