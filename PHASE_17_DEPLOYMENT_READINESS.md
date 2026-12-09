# PHASE 17 — DEPLOYMENT READINESS & RUNBOOK

## 1. Environment Variables
Configured in `.env.example`, `server/.env.example`, and `ai_backend/.env.example`:
- `PORT=3000`, `NODE_ENV=production`
- `PUBLIC_APP_URL=https://jarvis.yourdomain.com`
- `CORS_ORIGINS=https://jarvis.yourdomain.com`
- `CENTRAL_AI_ENDPOINT=http://10.0.1.50:8080` *(private VPC / loopback GGUF `llama-server` or vLLM server)*
- `CENTRAL_AI_MODEL=qwen2.5-14b-instruct-q4_k_m`
- `CENTRAL_AI_TIMEOUT_MS=60000`
- `CENTRAL_AI_AUTH_TOKEN=<shared-internal-secret>`
- `SESSION_SECRET=<64-hex-random-secret>`
- `COOKIE_SIGNING_SECRET=<64-hex-random-secret>`
- `AUTH_TOKEN_TTL_SEC=86400`
- `DATABASE_URL=sqlite:///data/jarvis_platform.db` *(or hosted `postgresql://...`)*
- `OBJECT_STORAGE_DIR=./data/object_storage` *(or `OBJECT_STORAGE_BUCKET` / `OBJECT_STORAGE_ENDPOINT`)*

Legacy migration: `LOCAL_LLM_ENDPOINT`, `LOCAL_LLM_MODEL`, and `LOCAL_LLM_TIMEOUT_MS` are automatically migrated to `CENTRAL_AI_*` with startup warnings.

## 2. Startup Sequence & Model Server Deployment
1. **Start Private Central Model Server (example with `llama-server`)**:
   ```bash
   llama-server -m /models/qwen2.5-14b-instruct-q4_k_m.gguf \
     --host 127.0.0.1 --port 8080 --ctx-size 8192 --api-key "$CENTRAL_AI_AUTH_TOKEN"
   ```
2. **Optional Python AI Brain Peer Service**:
   ```bash
   JARVIS_AI_RUNTIME=central CENTRAL_AI_ENDPOINT=http://127.0.0.1:8080 \
     uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000
   ```
3. **Build & Start Universal Web Server**:
   ```bash
   npm ci
   npm run build
   NODE_ENV=production npm start
   ```

## 3. Health Checks & Monitoring
- `GET /api/health` — Node Express process liveness
- `GET /api/platform/status` — Honest Central AI readiness (`READY` | `UNAVAILABLE` | `NOT_CONFIGURED`) without leaking internal endpoints
- `GET /api/ai/platform/status` — FastAPI Python platform health

## 4. Backup, Restore & Rollback
- **Database Backup**: Snapshot `PLATFORM_DATA_DIR/platform_state.json` (Node) and `jarvis_platform.db` via `sqlite3 .backup` alongside `OBJECT_STORAGE_DIR/users/`.
- **Rollback**: Stop services, restore snapshot directories atomically, and restart `npm start`.
- **Sandbox Boundary**: No public deployment was performed from this environment. Real external GGUF server verification must be run in the target host environment once `CENTRAL_AI_ENDPOINT` is provisioned.
