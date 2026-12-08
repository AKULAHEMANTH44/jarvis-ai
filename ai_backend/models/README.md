# Local GGUF Models Directory (`ai_backend/models/`)

JARVIS **never** automatically downloads multi-gigabyte model weights.
Place your manually downloaded, user-approved `.gguf` quantized model files in this folder.

All `*.gguf` files are excluded from Git via `.gitignore`.

## Recommended Quantized Models for Intel Core i7-1185G7 (16 GB RAM, CPU-Only)

| Model | Params | Quant | Approx. Disk | Approx. RAM (`n_ctx=4096`) | License | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`Qwen2.5-3B-Instruct`** *(Primary Recommendation)* | 3B | `Q4_K_M` | ~2.0 GB | ~2.9 GB | Qwen Research / verify upstream model card | Best general Q&A, instruction following & structured tool tags |
| **`Qwen2.5-Coder-3B-Instruct`** | 3B | `Q4_K_M` | ~2.0 GB | ~2.9 GB | Qwen Research / verify upstream model card | Stronger code explanation, debugging & generation |
| **`Qwen2.5-1.5B-Instruct`** | 1.5B | `Q4_K_M` | ~1.0 GB | ~1.7 GB | Apache-2.0 | Very light RAM footprint & faster CPU streaming |
| **`Llama-3.2-3B-Instruct`** | 3B | `Q4_K_M` | ~2.0 GB | ~3.0 GB | Llama 3.2 Community License | Natural conversation & summarization |
| **`SmolLM2-1.7B-Instruct`** | 1.7B | `Q4_K_M` | ~1.1 GB | ~1.8 GB | Apache-2.0 | Fast low-RAM fallback when memory is tight |

*(Verify exact upstream license terms and SHA-256 checksums before redistributing any model file.)*

## Manual Installation Steps

1. Download a single `.gguf` file from a trusted source (for example Hugging Face official GGUF repository).
2. Copy the `.gguf` file into `ai_backend/models/` (e.g. `ai_backend/models/qwen2.5-3b-instruct-q4_k_m.gguf`).
3. Start the Python backend (`uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000`).
4. Open **Local AI Brain** inside the JARVIS Command Center, select your model, and click **Load Model** — or call `POST /api/ai/brain/models/load`.
5. Optionally disconnect from the internet; inference runs 100% locally on CPU.
