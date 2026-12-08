"""Phase 14 Category T — Real local multimodal model integration test.

Cleanly skipped when real local multimodal runtimes/weights are not installed.
Never fakes a pass or downloads models automatically.
"""

from __future__ import annotations

import importlib.util
import shutil
import unittest
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"


def _has_real_gguf_and_llama() -> bool:
    if importlib.util.find_spec("llama_cpp") is None:
        return False
    if not MODELS_DIR.exists():
        return False
    return any(p.is_file() and p.suffix.lower() == ".gguf" for p in MODELS_DIR.rglob("*.gguf"))


def _has_real_multimodal_tool() -> bool:
    return bool(
        shutil.which("tesseract")
        or importlib.util.find_spec("faster_whisper") is not None
        or importlib.util.find_spec("rapidocr_onnxruntime") is not None
    )


class Phase14RealModelMultimodalTests(unittest.TestCase):
    @unittest.skipUnless(
        _has_real_gguf_and_llama() and _has_real_multimodal_tool(),
        "PENDING: Phase 14 real-model multimodal test requires llama-cpp-python, a user-approved .gguf model, and a local OCR/STT/VLM runtime.",
    )
    def test_t_real_local_multimodal_pipeline(self) -> None:
        from ai_backend.multimodal.model_registry import MultimodalModelRegistry

        registry = MultimodalModelRegistry(MODELS_DIR)
        summary = registry.get_summary()
        self.assertFalse(summary["auto_download_enabled"])
        self.assertFalse(summary["cloud_fallback_used"])
        self.assertGreaterEqual(summary["installed_count"], 1)


if __name__ == "__main__":
    unittest.main()
