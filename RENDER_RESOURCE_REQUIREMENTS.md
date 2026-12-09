# Render Compute, Memory & Disk Resource Requirements

## 1. Per-Component Memory & Storage Measurements

| Workload / Mode | Approximate RAM Required | Storage / Disk Required | Suitable Render Tier |
| --- | --- | --- | --- |
| **API Gateway + Persistence Only** (`ai_backend/requirements-render.txt`, `JARVIS_AI_RUNTIME=central`) | ~150–260 MB steady state (FastAPI, Uvicorn 1 worker, SQLite/psycopg, document generators) | 5 GB Persistent Disk (`/var/data` for SQLite DB + user object storage) | **Render Starter (512 MB RAM, 0.5 CPU)** for light traffic; **Render Standard (2 GB RAM, 1 CPU)** recommended for active concurrent uploads/document generation |
| **Co-Located `Qwen2.5-1.5B-Instruct` (`Q4_K_M`, ~1.1 GB GGUF) + KV Cache + FastAPI** | ~1.7–2.1 GB RSS peak | 5–10 GB Disk | Marginal on **Standard (2 GB RAM)** (high OOM risk under 4k context); use **Standard/Pro >= 4 GB RAM** |
| **Co-Located `Qwen2.5-3B-Instruct` (`Q4_K_M`, ~2.1 GB GGUF) + KV Cache + FastAPI** | ~2.9–3.4 GB RSS peak | 5–10 GB Disk | **Render Pro (4 GB RAM, 2 CPU)** minimum (Starter 512 MB & Standard 2 GB will OOM) |
| **7B Quantized Model (`Qwen2.5-7B-Instruct` `Q4_K_M`, ~4.7 GB GGUF)** | ~5.8–6.8 GB RSS peak + high CPU bandwidth needed | 10+ GB Disk | **Render Pro Plus (8 GB RAM)** or dedicated GPU/CPU inference server via `CENTRAL_AI_ENDPOINT` |

---

## 2. Recommended Render Plan & Architecture Guidance

1. **Best Reliability & Cost Efficiency**: Deploy `jarvis-central-backend` on **Render Starter (512 MB) or Render Standard (2 GB)** with `requirements-render.txt`, `JARVIS_AI_RUNTIME=central`, and a **5 GB Persistent Disk at `/var/data`**, pointing `CENTRAL_AI_ENDPOINT` to a separate 4–8+ GB RAM self-hosted `llama-server` / GPU compute instance.
2. **No Silent Free-Tier Promises**: Render Free web services spin down after 15 minutes of inactivity (causing 30–60s cold starts), disallow persistent disks, and cap RAM at 512 MB. Use **Starter** (`always-on` + Persistent Disk support) at minimum for production reliability.
3. **Worker Count**: Keep `--workers 1` (`uvicorn ... --workers 1`) on single-instance deployments so `SlidingWindowRateLimiter`, SQLite locks, and SSE stream cancellation stay consistent without cross-process split-brain.
