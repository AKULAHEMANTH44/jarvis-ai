# PHASE 16 — PERFORMANCE AND RESOURCE REPORT

## 1. Host Environment Measured
- **Sandbox Container Hardware**: Linux, `4` logical CPU cores, `4096.0 MB` total RAM (`3376.4 MB` available during benchmark, `procfs` monitor, process RSS `34.7 MB`).
- **Configured CPU-Friendly Defaults** (`ai_backend/config.py`):
  - `n_ctx = 4096`, `n_batch = 256`, `n_gpu_layers = 0`, `use_mmap = True`, `min_free_ram_mb = 1024`, `_default_cpu_threads()` balances 4–6 physical/logical threads so OS, browser, and Three.js rendering remain responsive on Intel i7-1185G7 / 16 GB RAM hosts.

## 2. Measured Host Python Micro-Benchmarks (Real Temp Disk Runs)
| Workload | Measured Latency | Notes |
|---|---:|---|
| SQLite `SupportingMemoryStore` 100 writes | **30.72 ms** | ~0.31 ms per `save_memory` record |
| SQLite `MemoryRetrievalEngine.retrieve` | **4.57 ms** | Keyword + recency + importance scoring over 100 records (`token_budget=600`) |
| 5-Page Stdlib PDF 1.4 Generation + Verification | **5.89 ms** | `DocumentCreationAgent` + `ResultVerificationEngine.verify_document(min_pages=5)` |
| Filesystem Duplicate Scan (40 files) | **3.79 ms** | SHA-256 hashing with size-bucketing |
| Composite Multi-Step DAG Plan Build | **8.25 ms** | Request understanding + dependency validation + checkpoint save |

## 3. Memory Guardrails & Resource Limits
- **GGUF RAM Guardrail** (`ai_backend/memory_monitor.py`): Checks `available_mb >= estimated_model_ram_mb + min_free_ram_mb` before model load to avoid OOM freezes.
- **Parallel Task Throttling** (`ai_backend/core/task_planner.py`): Limits concurrent read-only steps (`MAX_PARALLEL_SAFE_STEPS`) and falls back to sequential execution when free host RAM drops below threshold.
- **Multimodal Concurrency Caps** (`ai_backend/multimodal/performance.py`): Bounds concurrent voice/vision jobs, enforces minimum camera frame sampling interval, and rejects oversized frame queues cleanly.

## 4. Unbenchmarked Workloads (Honest Disclosure)
- **GGUF Inference Tok/s & Time-to-First-Token on Intel i7-1185G7 (16 GB RAM)**: **UNBENCHMARKED** in this Linux sandbox because no `.gguf` weights or `llama-cpp-python`/`llama-server` binary are installed here.
- **Three.js 60 FPS & MediaPipe Webcam Tracking**: Browser UI builds cleanly (`vite build`), while GPU/webcam FPS must be verified interactively on the target Windows desktop browser.
