# JARVIS — Phase 10 Model Compatibility Report

## 1. Target Hardware Profile
- **CPU**: Intel Core i7-1185G7 (4 cores / 8 threads, Tiger Lake, AVX2 + AVX-512 support)
- **RAM**: 16 GB system memory (shared with Windows OS, browser/Electron UI, and background apps)
- **GPU**: Integrated Intel Iris Xe (no dedicated NVIDIA GPU / CUDA)
- **OS**: Windows 10 / 11
- **Inference Mode**: CPU-only quantized GGUF via `llama-cpp-python` or local `llama-server`

> **Important Note on Numbers Below**: No `.gguf` model weights or `llama-cpp-python` wheel are installed in this Linux verification sandbox. All RAM and throughput figures below are **unverified hardware sizing estimates** for 4-bit quantized GGUF models on a 16 GB laptop — NOT measured benchmark results. Run `python ai_backend/scripts/benchmark_local_model.py` on the target Windows laptop after placing a user-approved `.gguf` file in `ai_backend/models/` to record real measurements.

## 2. Candidate Quantized GGUF Models (CPU-Friendly)

| Model | Params | Quantization | Approx. Disk Size *(est.)* | Approx. Runtime RAM *(est., n_ctx=2048–4096)* | Expected Role on i7-1185G7 |
|---|---|---|---|---|---|
| **Qwen2.5-3B-Instruct** *(Recommended primary)* | 3B | `Q4_K_M` | ~1.9–2.1 GB | ~3.2–4.2 GB | Strong general reasoning, coding, structured JSON/tool-call accuracy |
| **Llama-3.2-3B-Instruct** | 3B | `Q4_K_M` | ~2.0 GB | ~3.2–4.2 GB | Crisp conversational quality, instruction following |
| **Phi-3.5-mini-instruct** | 3.8B | `Q4_K_M` | ~2.3–2.4 GB | ~3.8–4.8 GB | Strong reasoning/math; slightly heavier on CPU latency |
| **Qwen2.5-1.5B-Instruct** *(Low-RAM / Fast option)* | 1.5B | `Q4_K_M` | ~1.0–1.1 GB | ~1.8–2.6 GB | Fast TTFT when multitasking with heavy desktop apps |
| **SmolLM2-1.7B-Instruct** | 1.7B | `Q4_K_M` | ~1.0–1.1 GB | ~1.8–2.5 GB | Lightweight fallback for constrained memory |
| **7B–8B Models** *(Not default)* | 7B–8B | `Q4_K_M` | ~4.4–4.9 GB | ~6.5–8.5 GB | High RAM pressure + noticeably slower CPU tok/s alongside browser/Electron |

## 3. Recommended Initial Configuration (i7-1185G7, 16 GB RAM)
- **Quantization**: `Q4_K_M` (best quality-to-RAM/speed ratio for CPU inference)
- **Context Length (`n_ctx`)**: `2048` default (`4096` when > 8 GB RAM is free)
- **CPU Threads (`n_threads`)**: `4` to `6` (leaves headroom for Windows UI and browser responsiveness; avoid saturating all 8 logical threads)
- **Max Concurrent Inferences**: `1` (enforced by `StreamingManager` semaphore to prevent CPU thrashing and memory spikes)
- **Temperature**: `0.2–0.4` for tool calls / coding, `0.6–0.7` for general conversation
- **Memory Guardrail**: `ModelManager` checks available system RAM before loading and blocks unsafe loads unless explicitly forced.

## 4. Manual Installation & Verification Steps (Windows)
1. Install Python backend dependencies:
   ```powershell
   pip install -r ai_backend/requirements.txt
   pip install llama-cpp-python
   ```
2. Download a user-approved `.gguf` file (e.g., `qwen2.5-3b-instruct-q4_k_m.gguf`) and place it directly inside `ai_backend/models/`.
3. Verify GGUF magic header detection & start the backend:
   ```powershell
   ai_backend\start_windows.bat
   ```
4. Run the real-model benchmark on the target laptop:
   ```powershell
   python ai_backend/scripts/benchmark_local_model.py --model qwen2.5-3b-instruct-q4_k_m.gguf
   ```
5. Run the real-model integration test:
   ```powershell
   python -m unittest ai_backend/tests/test_phase10_real_model.py -v
   ```
