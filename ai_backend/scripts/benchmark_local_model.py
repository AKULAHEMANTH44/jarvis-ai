"""Real-model CPU benchmark script for Phase 10 Local AI Brain.

Only runs when a user-approved .gguf model file AND llama-cpp-python are present.
Never fabricates benchmark measurements.

Usage:
    python ai_backend/scripts/benchmark_local_model.py --model qwen2.5-3b-instruct-q4_k_m.gguf
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_backend.config import BackendConfig  # noqa: E402
from ai_backend.memory_monitor import get_memory_snapshot  # noqa: E402
from ai_backend.model_manager import ModelManager  # noqa: E402
from ai_backend.runtime.base import GenerationRequest  # noqa: E402

PROMPTS = [
    "Explain recursion in programming in 3 concise sentences.",
    "What is the difference between a list and a tuple in Python?",
    "Give 3 practical tips for writing maintainable SQL queries.",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark a real local GGUF model on CPU.")
    parser.add_argument("--model", required=True, help="Relative .gguf filename inside ai_backend/models/")
    parser.add_argument("--ctx", type=int, default=4096, help="Context window size (n_ctx)")
    parser.add_argument("--threads", type=int, default=4, help="CPU threads")
    parser.add_argument("--max-tokens", type=int, default=128, help="Max tokens per prompt")
    args = parser.parse_args()

    cfg = BackendConfig.from_env()
    mgr = ModelManager(cfg)

    mem_before = get_memory_snapshot()
    t_load0 = time.perf_counter()
    try:
        loaded = mgr.load_model(args.model, n_ctx=args.ctx, n_threads=args.threads)
    except Exception as exc:
        print(json.dumps({"ok": False, "status": "PENDING_OR_UNAVAILABLE", "error": str(exc)}, indent=2))
        return 2
    load_ms = round((time.perf_counter() - t_load0) * 1000.0, 1)
    mem_after = get_memory_snapshot()

    runs = []
    for idx, prompt in enumerate(PROMPTS, start=1):
        req = GenerationRequest(
            messages=[
                {"role": "system", "content": cfg.system_prompt},
                {"role": "user", "content": prompt},
            ],
            max_tokens=args.max_tokens,
            temperature=0.2,
        )
        t0 = time.perf_counter()
        first_tok = None
        chunks = 0
        out = []
        for ch in mgr.stream_generate(req):
            if ch.delta:
                if first_tok is None:
                    first_tok = time.perf_counter()
                chunks += 1
                out.append(ch.delta)
        total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        ttft_ms = round((first_tok - t0) * 1000.0, 1) if first_tok else None
        tps = round(chunks / (total_ms / 1000.0), 2) if total_ms > 0 and chunks > 0 else None
        runs.append(
            {
                "run": idx,
                "prompt": prompt,
                "chunks": chunks,
                "first_token_latency_ms": ttft_ms,
                "completion_time_ms": total_ms,
                "approx_tokens_per_second": tps,
                "preview": "".join(out)[:140],
            }
        )

    mgr.unload_model()
    mem_unloaded = get_memory_snapshot()

    report = {
        "ok": True,
        "host": platform.platform(),
        "python": platform.python_version(),
        "model_id": loaded.model_id,
        "runtime": loaded.runtime_name,
        "n_ctx": loaded.n_ctx,
        "n_threads": loaded.n_threads,
        "model_load_time_ms": load_ms,
        "ram_before_mb": mem_before.to_dict(),
        "ram_after_load_mb": mem_after.to_dict(),
        "ram_after_unload_mb": mem_unloaded.to_dict(),
        "runs": runs,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
