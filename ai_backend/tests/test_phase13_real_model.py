"""Phase 13 Real Local GGUF Memory Integration Test (Category O).

Strictly separated from mock-based unit tests. Skips cleanly when
`llama-cpp-python` or a user-approved local `.gguf` model is absent.
"""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from ai_backend.config import BackendConfig
from ai_backend.context_manager import ConversationContextManager
from ai_backend.core.checkpoint_store import TaskCheckpointStore
from ai_backend.core.intelligence_orchestrator import IntelligenceOrchestrator
from ai_backend.core.memory_store import SupportingMemoryStore
from ai_backend.devices.task_engine import TaskExecutionEngine
from ai_backend.model_manager import ModelManager


def _find_local_gguf() -> Path | None:
    models_dir = BackendConfig.from_env().models_dir
    if not models_dir.exists():
        return None
    for cand in sorted(models_dir.glob("*.gguf")):
        if cand.is_file() and cand.stat().st_size > 1024 * 1024:
            return cand
    return None


_HAS_LLAMA_CPP = importlib.util.find_spec("llama_cpp") is not None
_REAL_GGUF = _find_local_gguf()


class Phase13RealModelMemoryTests(unittest.TestCase):
    @unittest.skipUnless(
        _HAS_LLAMA_CPP and _REAL_GGUF is not None,
        "PENDING: Phase 13 real-model memory test requires llama-cpp-python and a user-approved .gguf model in ai_backend/models/",
    )
    def test_o_real_gguf_memory_recall_and_project_isolation(self) -> None:
        assert _REAL_GGUF is not None
        cfg = BackendConfig.from_env()
        mm = ModelManager(cfg)
        mm.load_model(_REAL_GGUF.name, n_ctx=2048, n_threads=4)
        with tempfile.TemporaryDirectory() as td:
            store = SupportingMemoryStore(Path(td) / "mem.db")
            chk = TaskCheckpointStore(Path(td) / "chk.db")
            try:
                orch = IntelligenceOrchestrator(
                    cfg,
                    model_manager=mm,
                    context_manager=ConversationContextManager(cfg.system_prompt),
                    task_engine=TaskExecutionEngine(),
                    memory_store=store,
                    checkpoint_store=chk,
                )
                store.save_memory(
                    category="preference",
                    key="favorite_build_tool",
                    value="Vite with TypeScript strict mode",
                    project_id="proj-a",
                    importance=0.9,
                    user_approved=True,
                )
                store.save_memory(
                    category="preference",
                    key="favorite_build_tool",
                    value="Webpack legacy bundle",
                    project_id="proj-b",
                    importance=0.9,
                    user_approved=True,
                )
                res = orch.run_turn(
                    message="Which build tool do I prefer for this project? Answer concisely.",
                    project_id="proj-a",
                    max_tokens=80,
                    temperature=0.1,
                    enable_tools=False,
                )
                self.assertTrue(res["generated_by_local_model"])
                self.assertFalse(res["cloud_fallback_used"])
                self.assertGreaterEqual(res["retrieved_memories_count"], 1)
                self.assertIn("vite", res["reply"].lower())
                self.assertNotIn("webpack", res["reply"].lower())
            finally:
                store.close()
                chk.close()
                mm.unload_model()


if __name__ == "__main__":
    unittest.main()
