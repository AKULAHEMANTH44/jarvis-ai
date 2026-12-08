# JARVIS Independent Local Python AI Backend

An offline-first FastAPI intelligence service that runs a real quantized local language model (`.gguf`) on CPU using `llama.cpp` (`llama-cpp-python` in-process or a local loopback `llama-server`).

- **No Gemini, Groq, OpenAI, or Anthropic API keys required**
- **No external cloud fallback** — if no local model is loaded, chat endpoints return HTTP `503` (`MODEL_NOT_LOADED`) with clear setup instructions instead of fake predefined replies
- **No automatic multi-gigabyte downloads** — you choose and place `.gguf` files into `ai_backend/models/`
- **Loopback-only security** — binds to `127.0.0.1:8000`, restricts `JARVIS_LLAMA_SERVER_URL` to localhost, rejects path traversal/symlinks escaping `models_dir`, and validates GGUF headers

---

## Recommended GGUF Models (Intel Core i7-1185G7, ~16 GB RAM, CPU-Only)

Assuming ~6–8 GB of free RAM alongside Windows, Electron/Chrome, Three.js, and MediaPipe:

| Model | Quant | Disk | Est. RAM (`n_ctx=4096`) | Expected CPU Speed* | Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`Qwen2.5-3B-Instruct`** *(Default)* | `Q4_K_M` | ~2.0 GB | ~2.9 GB | ~8–14 tok/s | Best everyday balance |
| **`Qwen2.5-Coder-3B-Instruct`** | `Q4_K_M` | ~2.0 GB | ~2.9 GB | ~8–14 tok/s | Coding & Dev Studio |
| **`Llama-3.2-3B-Instruct`** | `Q4_K_M` | ~2.0 GB | ~3.0 GB | ~8–14 tok/s | Conversational fluency |
| **`Phi-3.5-mini-instruct` (3.8B)** | `Q4_K_M` | ~2.4 GB | ~3.6 GB | ~6–11 tok/s | Analytical & math reasoning |
| **`SmolLM2-1.7B-Instruct`** | `Q4_K_M` | ~1.1 GB | ~1.8 GB | ~16–24 tok/s | Low-RAM fast fallback |
| **`Qwen2.5-7B-Instruct`** | `Q4_K_M` | ~4.7 GB | ~6.3 GB | ~3–6 tok/s | Higher quality (slower on CPU) |

*\*Approximate Tiger Lake 4C/8T ranges; actual speed depends on thermals, power profile, prompt length, and background apps.*

---

## Local Setup (Windows PowerShell)

```powershell
python -m venv ai_backend\.venv
.\ai_backend\.venv\Scripts\Activate.ps1
pip install fastapi uvicorn[standard] pydantic psutil httpx pytest

# Option A (Recommended): Prebuilt CPU wheel for llama-cpp-python
pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu

# Option B: Use prebuilt llama.cpp llama-server binary on 127.0.0.1:8080
#   set JARVIS_AI_RUNTIME=llama_server
```

1. Manually download a quantized `.gguf` model (for example `qwen2.5-3b-instruct-q4_k_m.gguf`) and place it in `ai_backend/models/`.
2. Start the backend from the repository root:
   ```powershell
   uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000
   ```
3. Load your model:
   ```powershell
   curl -X POST http://127.0.0.1:8000/api/ai/models/load ^
     -H "Content-Type: application/json" ^
     -d "{\"model_id\":\"qwen2.5-3b-instruct-q4_k_m.gguf\",\"n_ctx\":4096,\"n_threads\":4}"
   ```
4. Once loaded, disconnect from the internet — inference runs 100% locally.

---

## REST & Streaming API Endpoints

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/ai/health` | Fast liveness & model-loaded check |
| `GET` | `/api/ai/status` | Full readiness state (`ready`, `runtime_missing`, `model_missing`, `model_unloaded`), runtime availability, and RAM snapshot |
| `GET` | `/api/ai/memory` | Live host RAM & process RSS telemetry |
| `GET` | `/api/ai/models` | Discovered local `.gguf` files (with header validation & RAM estimates) + recommended hardware catalog |
| `POST` | `/api/ai/models/load` | Load a `.gguf` model with configurable `n_ctx`, `n_threads`, `n_batch`, `n_gpu_layers` |
| `POST` | `/api/ai/models/unload` | Unload the active model and release memory |
| `POST` | `/api/ai/chat` | Synchronous multi-turn chat completion |
| `POST` | `/api/ai/chat/stream` | Server-Sent Events (`meta`, `token`, `done`, `error`) streaming chat completion |
| `POST` | `/api/ai/chat/cancel` | Cancel an in-flight generation |
| `GET` | `/api/ai/conversations` | List active conversation sessions |
| `POST` | `/api/ai/conversations` | Create a new conversation session |
| `GET` | `/api/ai/conversations/{session_id}` | Read messages in a session |
| `DELETE` | `/api/ai/conversations/{session_id}` | Delete a session |

---

## Honest Capabilities & Limitations

- A quantized 3B–4B CPU model is genuinely offline and capable of solid conversational Q&A, explanations, drafting, summaries, and small-to-medium coding help.
- It is **not** equivalent to frontier cloud models on obscure trivia, very long multi-file refactoring, or hard competition math, and it has no knowledge of events after its training cutoff while offline.
- Long prompts (near `n_ctx`) take noticeably longer to prefill on CPU-only hardware.

---

## Running Tests

Core unit tests run with Python's standard library (no extra packages needed):

```bash
python3 -m unittest discover -s ai_backend/tests -v
```
