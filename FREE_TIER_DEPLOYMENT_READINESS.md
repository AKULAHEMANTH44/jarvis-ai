# JARVIS — Free-Tier Deployment Readiness

## 1. Status Summary
- **Render Free API Gateway (`jarvis-ai`)**: **READY FOR DEPLOYMENT AS FREE API GATEWAY** (`FREE_DEMO` ephemeral storage + `MODEL_UNAVAILABLE` AI readiness until a self-hosted worker is connected).
- **Cloud Run Node Host (`node server.ts`)**: **FIXED & VERIFIED** under Node `v22.24.0` native TypeScript ESM strip-types (`NODE_ESM_OK`, `tsc`, and `vite build` pass).
- **Live Render Deployment & Live AI Inference**: **NOT RUN / UNVERIFIED** (no deployment, git push, or model download was performed per constraints).

## 2. Exact Render Configuration Values
- **Service Name**: `jarvis-ai`
- **Runtime**: `Python 3` (`python`)
- **Plan**: `free`
- **Root Directory**: blank in dashboard (`.` in `render.yaml`)
- **Build Command**:
  ```bash
  pip install --upgrade pip && pip install -r ai_backend/requirements-render.txt
  ```
- **Start Command**:
  ```bash
  uvicorn ai_backend.app:app --host 0.0.0.0 --port $PORT --workers 1 --timeout-graceful-shutdown 30
  ```
- **Health Check Path**: `/api/ai/health`
- **Initial Environment Variables**:
  ```text
  JARVIS_ENV=production
  JARVIS_AI_RUNTIME=central
  JARVIS_STORAGE_MODE=FREE_DEMO
  JARVIS_AUTOLOAD_MODEL=false
  JARVIS_BACKGROUND_AUTOLOAD=false
  JARVIS_AI_AUTH_TOKEN=<GENERATED_32_BYTE_SECRET>
  ```
- **Add After Verifying Frontend Origin**:
  ```text
  PUBLIC_APP_URL=<VERIFIED_FRONTEND_URL>
  CORS_ORIGINS=<VERIFIED_FRONTEND_ORIGINS>
  ```

## 3. Exact Automated Verification Results (Run Locally)
| Check Command | Outcome | Counts / Exact Details |
|---|---|---|
| `NODE_ENV=test node -e "import('./server.ts').then(() => console.log('NODE_ESM_OK'))"` | **PASS** | Prints `NODE_ESM_OK` (exit `0` on Node `v22.24.0`) |
| `npx tsc -p tsconfig.node.json --noEmit` | **PASS** | Exit `0` |
| `npm run build` (`tsc && vite build`) | **PASS** | Built `dist/` in 11.96s (exit `0`) |
| `npm test` (`vitest run`) | **PASS** | **24 files passed**, **252 passed**, **1 skipped** (`verifies live central inference endpoint when configured` skipped because `CENTRAL_AI_ENDPOINT` is unset) |
| `python3 -m compileall -q ai_backend` | **PASS** | Exit `0` |
| `python3 -m unittest discover -s ai_backend/tests -p 'test_*.py' -v` | **PASS** | **140 tests ran**: **131 passed**, **9 skipped** (7 FastAPI `TestClient` tests skipped because `fastapi`/`httpx` are absent in this Node sandbox Python; 2 live model tests skipped because `CENTRAL_AI_ENDPOINT` & `JARVIS_REAL_MODEL_ID` are unset) |
| `python3 -m ai_backend.tests.test_phase9_windows_audit` | **PASS** | **4 tests passed** (exit `0`) |

## 4. Remaining External / Operational Blockers Before Full Production
1. **No AI Responses Until Worker Attached**: Add `JARVIS_INFERENCE_WORKER_ENDPOINT` (or `CENTRAL_AI_ENDPOINT`) + `CENTRAL_AI_AUTH_TOKEN` when a separate self-hosted GPU/CPU inference worker is online.
2. **Temporary `FREE_DEMO` Data Loss**: Add a managed PostgreSQL `DATABASE_URL` + persistent object storage to leave `FREE_DEMO` mode.
3. **Full FastAPI Route Execution**: `fastapi` and `httpx` are installed during Render's `pip install -r ai_backend/requirements-render.txt` build step, so the 7 skipped `TestClient` tests must be verified in a Python environment with those dependencies installed.
4. **Confirmed Live Health Probe**: After deploying on Render, verify `GET https://<service>.onrender.com/api/ai/health` returns `200` with `"gateway_status": "ONLINE"`, `"ai_readiness": "MODEL_UNAVAILABLE"`, and `"storage_mode": "FREE_DEMO"`.
