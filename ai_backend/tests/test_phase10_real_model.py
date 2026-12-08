"""Separate real-model integration test for Phase 10 Local AI Brain.

Only executes when:
1. ``llama-cpp-python`` is installed, AND
2. A user-approved, valid ``.gguf`` model file exists in ``ai_backend/models/``
   (or specified via ``JARVIS_REAL_MODEL_ID``).

When those prerequisites are absent, this test cleanly skips with status PENDING
so mocked tests are NEVER conflated with real local model inference.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from ai_backend.config import BackendConfig
from ai_backend.model_manager import ModelManager
from ai_backend.runtime.base import GenerationRequest

try:
    import llama_cpp  # type: ignore  # noqa: F401

    _HAS_LLAMA_CPP = True
except ImportError:
    _HAS_LLAMA_CPP = False


def _find_real_gguf() -> str | None:
    cfg = BackendConfig.from_env()
    explicit = os.getenv("JARVIS_REAL_MODEL_ID", "").strip()
    if explicit:
        candidate = cfg.models_dir / explicit
        if candidate.exists() and candidate.is_file():
            return explicit
    if cfg.models_dir.exists():
        for p in sorted(cfg.models_dir.rglob("*.gguf")):
            if p.is_file() and p.stat().st_size > 1024 * 1024:
                return p.relative_to(cfg.models_dir).as_posix()
    return None


_REAL_MODEL_ID = _find_real_gguf()


@unittest.skipUnless(
    _HAS_LLAMA_CPP and _REAL_MODEL_ID is not None,
    "PENDING: Real-model verification requires llama-cpp-python and a user-approved .gguf model in ai_backend/models/",
)
class Phase10RealModelIntegrationTests(unittest.TestCase):
    def test_real_gguf_load_stream_and_unload(self) -> None:
        assert _REAL_MODEL_ID is not None
        cfg = BackendConfig.from_env()
        mgr = ModelManager(cfg)
        loaded = mgr.load_model(_REAL_MODEL_ID, n_ctx=2048, n_threads=cfg.n_threads)
        try:
            self.assertEqual(loaded.model_id, _REAL_MODEL_ID)
            req = GenerationRequest(
                messages=[
                    {"role": "system", "content": "Answer concisely in one sentence."},
                    {"role": "user", "content": "What is the capital of France?"},
                ],
                max_tokens=32,
                temperature=0.0,
            )
            chunks = [c.delta for c in mgr.stream_generate(req) if c.delta]
            reply = "".join(chunks).strip()
            self.assertGreater(len(reply), 0)
            self.assertIn("paris", reply.lower())
        finally:
            self.assertTrue(mgr.unload_model())


if __name__ == "__main__":
    unittest.main()
