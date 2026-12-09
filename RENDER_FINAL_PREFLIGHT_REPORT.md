# JARVIS — RENDER FINAL PREFLIGHT REPORT

**Date/Time**: 2026-12-09  
**Status**: Preflight Verified & Ready (Zero Code Changes Pending)

---

## 1. Executive Summary

This report summarizes the final configuration corrections for Phase 17 central deployment of JARVIS on Render and Google AI Studio:
1. **Endpoint Separation**: Clearly distinguished the Google AI Studio BFF target (Render Gateway URL) from the Render Gateway inference worker target (Private `llama-server` / open-weight worker), supporting both `CENTRAL_AI_ENDPOINT` and `JARVIS_INFERENCE_WORKER_ENDPOINT`.
2. **Authentication Boundaries**: Enforced strict server-side credential isolation (zero browser exposure of bearer tokens, no `VITE_` leakage), and verified fail-closed handling for missing and invalid credentials (`401 UNAUTHORIZED`).
3. **Model Autoload & Health Decoupling**: Verified that `JARVIS_AI_RUNTIME=central` bypasses local `.gguf` file checks on startup, and separated gateway liveness (`/api/ai/health` -> `200`) from inference worker readiness (`/health` -> `200` or `503`).

---

## 2. Verification & Test Results

- **Python Unit & Integration Tests**: 139 tests passed successfully (`python3 -m unittest discover -s ai_backend/tests -p 'test_*.py'`).
- **TypeScript / Vitest Tests**: 251 tests passed successfully (`npm test`).
- **Compilation & Linting**: `compile_applet` and `lint_applet` passed with zero errors or warnings.

---

## 3. Exact Connection Configuration Summary

### Google AI Studio Server-Side Env Vars (`server/config.ts`)
- `PUBLIC_APP_URL` = `https://ais-pre-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app`
- `CORS_ORIGINS` = `https://ais-dev-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app,https://ais-pre-at3fdtmjzchzuwbrxkb5ut-532163844889.us-west2.run.app`
- `CENTRAL_AI_ENDPOINT` = `https://<your-render-gateway-service>.onrender.com`
- `CENTRAL_AI_AUTH_TOKEN` = `<strong-random-32+-char-secret>`
- `CENTRAL_AI_MODEL` = `qwen2.5-3b-instruct`

### Render Gateway Service-Side Env Vars (`ai_backend/config.py`)
- `JARVIS_ENV` = `production`
- `JARVIS_AI_HOST` = `0.0.0.0`
- `JARVIS_AI_RUNTIME` = `central`
- `JARVIS_INFERENCE_WORKER_ENDPOINT` = `https://<your-private-inference-worker>.internal`
- `JARVIS_AI_AUTH_TOKEN` = `<strong-random-32+-char-secret>`
- `CENTRAL_AI_AUTH_TOKEN` = `<strong-random-32+-char-secret>`
- `DATABASE_URL` = `sqlite:////var/data/jarvis_platform.db`
- `OBJECT_STORAGE_DIR` = `/var/data/object_storage`
- `JARVIS_ADMIN_EMAILS` = `<operator-email>`

---

## 4. Remaining Blockers / User Action Items
- Provision Render Web Service with a Persistent Disk at `/var/data`.
- Set secrets (`JARVIS_AI_AUTH_TOKEN`, `CENTRAL_AI_ENDPOINT`, `CENTRAL_AI_AUTH_TOKEN`) in the Render Dashboard and Google AI Studio.
- No further code corrections required. STOP and wait for user approval.
