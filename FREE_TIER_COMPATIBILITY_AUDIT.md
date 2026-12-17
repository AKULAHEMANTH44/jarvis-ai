# JARVIS — Free-Tier Compatibility Audit

## 1. Purpose & Scope
This audit evaluates the repository's readiness for a **Render Free Web Service** deployment (`jarvis-ai`, Python 3, 512 MB RAM, 0.1 CPU, ephemeral local filesystem, no persistent disk, no GGUF model hosting, and zero paid or external cloud AI API dependencies).

## 2. Executive Verdict
- **API Gateway & Platform Control Plane**: **COMPATIBLE** with Render Free Tier after converting `render.yaml`, `Dockerfile.render`, `ai_backend/config.py`, `ai_backend/app.py`, `ai_backend/platform/store.py`, `server/config.ts`, and `server/platformRoutes.ts` to explicit `FREE_DEMO` ephemeral mode.
- **Central Self-Hosted AI Inference**: **SEPARATED BY DESIGN**. The 512 MB Render Free web gateway must keep `JARVIS_AI_RUNTIME=central`, `JARVIS_AUTOLOAD_MODEL=false`, and `CENTRAL_AI_ENDPOINT` unset until a separate self-hosted inference worker is attached.
- **Cloud Run Node Entry (`node server.ts`)**: Fixed Node v22 native TypeScript ESM import failure (`ERR_MODULE_NOT_FOUND` on `.js` specifiers and non-`type` interface imports) across `server.ts`, `server/*.ts`, and `tsconfig.node.json`.

## 3. Exact Service Configuration Verified Against User Commands
| Field | Value in `render.yaml` & Commands |
|---|---|
| Service name | `jarvis-ai` |
| Runtime | Python 3 (`python` / Python `3.11.11`) |
| Plan | `free` (no `disk:` mount block) |
| Root directory | `.` (blank in Render Dashboard) |
| Build command | `pip install --upgrade pip && pip install -r ai_backend/requirements-render.txt` |
| Start command | `uvicorn ai_backend.app:app --host 0.0.0.0 --port $PORT --workers 1 --timeout-graceful-shutdown 30` |
| Health check path | `/api/ai/health` |

## 4. Dependency & Memory Budget Audit (`ai_backend/requirements-render.txt`)
- Excludes `llama-cpp-python`, CUDA/native C++ build toolchains, and heavy desktop/audio packages so Render's free build container stays within memory limits.
- Includes `fastapi`, `uvicorn[standard]`, `pydantic`, `psutil`, `httpx`, `psycopg[binary]`, and document generators (`reportlab`, `python-docx`, `openpyxl`, `python-pptx`).
- Running `--workers 1` with `JARVIS_AUTOLOAD_MODEL=false` and `JARVIS_BACKGROUND_AUTOLOAD=false` prevents redundant worker processes and prevents GGUF weight allocation inside 512 MB RAM.

## 5. Free-Tier Limitations Disclosed Honestly
1. **No persistent disk on Render Free**: User registrations, sessions, conversations, opted-in memories, tasks, and generated files are temporary (`FREE_DEMO`) and can disappear on restart, redeploy, or idle spin-down.
2. **Cold starts / spin-down**: Render Free sleeps after inactivity and cold-starts fresh containers with clean `/tmp/jarvis_free_demo`.
3. **No live AI model on gateway**: Until an operator connects a private self-hosted inference worker via `JARVIS_INFERENCE_WORKER_ENDPOINT` / `CENTRAL_AI_ENDPOINT`, inference endpoints return HTTP `503` with `MODEL_UNAVAILABLE`.
4. **No external fallback**: The Python central gateway never falls back to external commercial APIs.
