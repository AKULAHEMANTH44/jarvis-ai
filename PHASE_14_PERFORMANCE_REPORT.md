# JARVIS Phase 14 — Performance Report

**Module:** `ai_backend/multimodal/performance.py` (`MultimodalResourceController`)  
**Target Hardware Profile:** Intel Core i7-1185G7 (4C/8T), 16 GB RAM, CPU-only

---

## 1. Real-Time Controls Implemented

| Control | Default Value | Purpose |
| --- | --- | --- |
| **Camera Frame Sampling** | `min_frame_interval_ms = 1000.0` (1.0 Hz) | Prevents continuous webcam frames from saturating CPU cores; skipped frames increment `dropped_frames`. |
| **Bounded Vision Queue** | `max_pending_vision = 2` | Rejects burst overflow immediately (`VISION_QUEUE_FULL`, HTTP 429) instead of buffering large images in RAM. |
| **Bounded Voice Queue** | `max_pending_voice = 2` | Prevents unbounded audio backlog (`VOICE_QUEUE_FULL`, HTTP 429). |
| **Concurrency Limits** | `max_concurrent_vision = 1`, `max_concurrent_voice = 1` | Keeps CPU inference predictable on 4 physical cores. |
| **Configurable Image Resolution** | `default_max_image_dim = 1024` (range `256..2048`) | Allows lowering resolution (`512px`, `768px`, `1024px`) in the UI before heavy VLM processing. |
| **RAM Headroom Guardrail** | `min_free_ram_mb = 1024.0` | Refuses heavy vision inference (`INSUFFICIENT_RAM`, HTTP 503) when free RAM drops below the threshold. |
| **Cooperative Cancellation** | `CancellationToken` + `/api/ai/multimodal/cancel` | Aborts long-running local OCR/VLM/voice jobs cleanly and releases semaphore slots & temp files. |

---

## 2. Honest Benchmark Disclosure

- **No 60 FPS vision inference is promised or claimed.**
- Real end-to-end latency (`ms/frame`, Whisper `RTF`, VLM `tokens/sec`) on the Intel i7-1185G7 has **not** been benchmarked in this sandbox because `llama-cpp-python`, `faster-whisper`, and quantized multimodal weights are not installed here.
- Recommended CPU-friendly local weights when deploying on 16 GB RAM: Whisper `tiny`/`base` `int8`, Piper `onnx` voice, Tesseract OCR / RapidOCR, and a `2B–4B Q4_K_M` VLM (e.g., Qwen2-VL-2B or SmolVLM) run sequentially with text LLM inference if free RAM is tight.
