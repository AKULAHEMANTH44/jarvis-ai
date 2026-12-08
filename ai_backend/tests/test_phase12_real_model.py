"""Separate Phase 12 Real Local GGUF Model Reasoning & Planning Integration Test.

Runs ONLY when ``llama-cpp-python`` is installed AND a user-approved ``.gguf``
model file is present inside ``ai_backend/models/``. Cleanly skipped otherwise.
Never fabricates real-model results.
"""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from ai_backend.config import BackendConfig
from ai_backend.context_manager import ConversationContextManager
from ai_backend.core.intelligence_orchestrator import IntelligenceOrchestrator
from ai_backend.devices.task_engine import TaskExecutionEngine
from ai_backend.model_manager import ModelManager
from ai_backend.model_registry import ModelRegistry


def _find_real_gguf() -> Path | None:
    models_dir = Path(__file__).resolve().parent.parent / "models"
    if not models_dir.is_dir():
        return None
    for p in sorted(models_dir.glob("*.gguf")):
        if p.is_file() and p.stat().st_size > 1_000_000:
            return p
    return None


_HAS_LLAMA_CPP = importlib.util.find_spec("llama_cpp") is not None
_REAL_MODEL = _find_real_gguf()


@unittest.skipUnless(
    _HAS_LLAMA_CPP and _REAL_MODEL is not None,
    "PENDING: Phase 12 real-model reasoning test requires llama-cpp-python and a user-approved .gguf model in ai_backend/models/",
)
class Phase12RealModelReasoningTests(unittest.TestCase):
    def test_real_gguf_intent_and_multi_step_plan(self) -> None:
        assert _REAL_MODEL is not None
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            cfg = BackendConfig(models_dir=_REAL_MODEL.parent)
            mm = ModelManager(cfg, registry=ModelRegistry(_REAL_MODEL.parent))
            orch = IntelligenceOrchestrator(
                cfg,
                model_manager=mm,
                context_manager=ConversationContextManager(default_system_prompt=cfg.system_prompt),
                task_engine=TaskExecutionEngine(approved_roots=[ws]),
            )
            try:
                orch.load_model_managed(_REAL_MODEL.name, n_ctx=2048, n_threads=4)
                intent = orch.understand_request(
                    user_request=f"Create a project folder inside {ws} and summarize its contents",
                    session_id="real-p12",
                    destination=str(ws),
                    use_llm=True,
                )
                self.assertTrue(intent.llm_reasoning_available)
                plan = orch.plan_unified_task(
                    user_request=f"Create a folder named RealModelTest inside {ws}",
                    session_id="real-p12",
                    destination=str(ws),
                    use_llm=True,
                )
                self.assertGreaterEqual(len(plan.steps), 1)
            finally:
                orch.unload_model_managed()


if __name__ == "__main__":
    unittest.main()
