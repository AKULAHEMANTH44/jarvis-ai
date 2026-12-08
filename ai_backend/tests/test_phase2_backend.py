"""Unit tests for Phase 2 Python Local AI Backend.

Runs with Python's standard library ``unittest`` (and adds FastAPI HTTP route
tests automatically when ``fastapi`` + ``httpx`` are installed).

Note: Tests use an in-memory ``FakeModelRuntime`` test double to verify
orchestration, lifecycle, streaming, context windowing, security, and error
contracts without requiring a multi-gigabyte GGUF download in CI/sandbox.
"""

from __future__ import annotations

import json
import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Iterator, List, Optional
from unittest import mock

from ai_backend.config import BackendConfig, is_loopback_url
from ai_backend.context_manager import ConversationContextManager
from ai_backend.memory_monitor import MemorySnapshot, estimate_model_ram_mb, get_memory_snapshot
from ai_backend.model_manager import ModelManager
from ai_backend.model_registry import ModelRegistry, detect_quantization_tag
from ai_backend.runtime.base import (
    GenerationRequest,
    GenerationResult,
    InsufficientMemoryError,
    InvalidModelError,
    LoadedModelState,
    ModelLoadOptions,
    ModelNotFoundError,
    ModelNotLoadedError,
    ModelRuntime,
    RuntimeAvailability,
    RuntimeUnavailableError,
    StreamChunk,
)
from ai_backend.security import (
    PathSecurityError,
    inspect_gguf_header,
    redact_secrets,
    resolve_model_path,
    validate_loopback_endpoint,
    validate_session_id,
    verify_optional_bearer_token,
)
from ai_backend.service import LocalAIService


def _write_fake_gguf(path: Path, version: int = 3, payload_bytes: int = 1024) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = b"GGUF" + struct.pack("<I", version)
    path.write_bytes(header + (b"\x00" * payload_bytes))


class FakeModelRuntime(ModelRuntime):
    """Deterministic test double implementing ``ModelRuntime`` for contract tests."""

    name = "llama_cpp"

    def __init__(self, available: bool = True, tokens: Optional[List[str]] = None) -> None:
        self._available = available
        self._tokens = tokens or ["Hello", ", ", "sir", "."]
        self._state: Optional[LoadedModelState] = None
        self.last_request: Optional[GenerationRequest] = None

    def check_availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(
            name=self.name,
            available=self._available,
            version="test-double-1.0" if self._available else None,
            reason=None if self._available else "Fake runtime disabled",
        )

    def is_loaded(self) -> bool:
        return self._state is not None

    def get_loaded_state(self) -> Optional[LoadedModelState]:
        return self._state

    def load_model(self, options: ModelLoadOptions) -> LoadedModelState:
        if not self._available:
            raise RuntimeUnavailableError("Fake runtime unavailable")
        self._state = LoadedModelState(
            runtime_name=self.name,
            model_id=options.model_id,
            model_path=str(options.model_path) if options.model_path else None,
            n_ctx=options.n_ctx,
            n_threads=options.n_threads,
            n_batch=options.n_batch,
            n_gpu_layers=options.n_gpu_layers,
            loaded_at=time.time(),
            load_duration_ms=4.2,
        )
        return self._state

    def unload_model(self) -> bool:
        was_loaded = self._state is not None
        self._state = None
        return was_loaded

    def generate(
        self,
        request: GenerationRequest,
        cancel_event: Optional[threading.Event] = None,
    ) -> GenerationResult:
        if self._state is None:
            raise ModelNotLoadedError("No model loaded")
        self.last_request = request
        text = "".join(self._tokens)
        return GenerationResult(
            text=text,
            model_id=self._state.model_id,
            runtime_name=self.name,
            finish_reason="stop",
            prompt_tokens=20,
            completion_tokens=len(self._tokens),
            total_tokens=20 + len(self._tokens),
            duration_ms=12.5,
            tokens_per_second=320.0,
        )

    def stream_generate(
        self,
        request: GenerationRequest,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[StreamChunk]:
        if self._state is None:
            raise ModelNotLoadedError("No model loaded")
        self.last_request = request
        for idx, tok in enumerate(self._tokens):
            if cancel_event is not None and cancel_event.is_set():
                yield StreamChunk(delta="", finish_reason="cancelled")
                return
            is_last = idx == len(self._tokens) - 1
            yield StreamChunk(
                delta=tok,
                finish_reason="stop" if is_last else None,
                prompt_tokens=20 if is_last else None,
                completion_tokens=len(self._tokens) if is_last else None,
                total_tokens=(20 + len(self._tokens)) if is_last else None,
            )


class SecurityAndConfigTests(unittest.TestCase):
    def test_loopback_validation_blocks_external_and_cloud_hosts(self) -> None:
        self.assertTrue(is_loopback_url("http://127.0.0.1:8080"))
        self.assertTrue(is_loopback_url("http://localhost:11434"))
        self.assertTrue(is_loopback_url("http://[::1]:8080"))
        self.assertFalse(is_loopback_url("https://api.openai.com/v1"))
        self.assertFalse(is_loopback_url("https://generativelanguage.googleapis.com"))
        self.assertFalse(is_loopback_url("http://169.254.169.254/latest/meta-data"))
        self.assertFalse(is_loopback_url("http://10.0.0.5:8080"))
        self.assertFalse(is_loopback_url("file:///etc/passwd"))
        with self.assertRaises(ValueError):
            validate_loopback_endpoint("https://api.groq.com/openai/v1")

    def test_config_rejects_external_llama_server_url(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_LLAMA_SERVER_URL": "https://api.openai.com"}):
            with self.assertRaises(ValueError):
                BackendConfig.from_env()

    def test_config_strips_wildcard_cors_origin(self) -> None:
        with mock.patch.dict(os.environ, {"JARVIS_ALLOWED_ORIGINS": "*,http://127.0.0.1:3000"}):
            cfg = BackendConfig.from_env()
            self.assertEqual(cfg.allowed_origins, ["http://127.0.0.1:3000"])

    def test_resolve_model_path_blocks_traversal_absolute_symlink_and_wrong_ext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models_dir = root / "models"
            outside_dir = root / "outside"
            models_dir.mkdir()
            outside_dir.mkdir()

            valid_file = models_dir / "qwen2.5-3b-instruct-q4_k_m.gguf"
            _write_fake_gguf(valid_file)

            outside_file = outside_dir / "secret.gguf"
            _write_fake_gguf(outside_file)

            self.assertEqual(resolve_model_path(models_dir, "qwen2.5-3b-instruct-q4_k_m.gguf"), valid_file.resolve())

            for bad in (
                "../outside/secret.gguf",
                "/etc/passwd.gguf",
                "C:\\Windows\\system32\\test.gguf",
                "model.bin",
                "bad\x00name.gguf",
                "",
            ):
                with self.assertRaises(PathSecurityError):
                    resolve_model_path(models_dir, bad)

            link_path = models_dir / "escape.gguf"
            try:
                link_path.symlink_to(outside_file)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(PathSecurityError):
                    resolve_model_path(models_dir, "escape.gguf")

    def test_gguf_header_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            good = p / "good.gguf"
            _write_fake_gguf(good, version=3)
            ok, ver, err = inspect_gguf_header(good)
            self.assertTrue(ok)
            self.assertEqual(ver, 3)
            self.assertIsNone(err)

            bad_magic = p / "bad.gguf"
            bad_magic.write_bytes(b"NOT_GGUF_DATA")
            ok, ver, err = inspect_gguf_header(bad_magic)
            self.assertFalse(ok)
            self.assertIsNone(ver)
            self.assertIn("magic", (err or "").lower())

            bad_ver = p / "badver.gguf"
            _write_fake_gguf(bad_ver, version=99)
            ok, ver, err = inspect_gguf_header(bad_ver)
            self.assertFalse(ok)
            self.assertEqual(ver, 99)

    def test_session_id_and_bearer_auth_and_redaction(self) -> None:
        self.assertEqual(validate_session_id("sess_01-abc"), "sess_01-abc")
        with self.assertRaises(ValueError):
            validate_session_id("../bad")
        with self.assertRaises(ValueError):
            validate_session_id("has space")

        self.assertTrue(verify_optional_bearer_token("", None))
        self.assertFalse(verify_optional_bearer_token("secret-token", None))
        self.assertFalse(verify_optional_bearer_token("secret-token", "Bearer wrong"))
        self.assertTrue(verify_optional_bearer_token("secret-token", "Bearer secret-token"))

        redacted = redact_secrets("key=sk-1234567890abcdef and AIzaSyA1234567890abcdef")
        self.assertNotIn("sk-1234567890abcdef", redacted)
        self.assertNotIn("AIzaSyA1234567890abcdef", redacted)


class RegistryAndMemoryTests(unittest.TestCase):
    def test_memory_snapshot_and_estimator(self) -> None:
        snap = get_memory_snapshot()
        self.assertGreaterEqual(snap.cpu_count_logical, 1)
        self.assertIn(snap.source, ("psutil", "procfs", "win32", "unavailable"))
        if snap.source != "unavailable":
            self.assertGreater(snap.total_mb, 0)
        est = estimate_model_ram_mb(2 * 1024 * 1024 * 1024, n_ctx=4096)
        self.assertGreater(est, 2500)
        self.assertLess(est, 4000)

    def test_registry_discovers_valid_and_invalid_gguf_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            _write_fake_gguf(mdir / "qwen2.5-3b-instruct-q4_k_m.gguf", version=3)
            (mdir / "corrupt-Q5_K_M.gguf").write_bytes(b"corrupt")
            (mdir / "readme.txt").write_text("ignore me", encoding="utf-8")

            reg = ModelRegistry(mdir)
            found = reg.list_models()
            self.assertEqual(len(found), 2)
            by_id = {m.id: m for m in found}
            self.assertTrue(by_id["qwen2.5-3b-instruct-q4_k_m.gguf"].gguf_valid)
            self.assertEqual(by_id["qwen2.5-3b-instruct-q4_k_m.gguf"].quantization, "Q4_K_M")
            self.assertFalse(by_id["corrupt-Q5_K_M.gguf"].gguf_valid)
            self.assertEqual(detect_quantization_tag("Phi-3.5-mini-IQ4_XS.gguf"), "IQ4_XS")
            self.assertGreaterEqual(len(reg.get_recommendations()), 5)


class ModelManagerAndServiceTests(unittest.TestCase):
    def _make_memory(self, available_mb: float) -> MemorySnapshot:
        return MemorySnapshot(
            total_mb=16384.0,
            available_mb=available_mb,
            used_mb=16384.0 - available_mb,
            percent_used=round(((16384.0 - available_mb) / 16384.0) * 100.0, 1),
            process_rss_mb=120.0,
            cpu_count_logical=8,
            platform="Linux",
            source="procfs",
        )

    def test_honest_error_when_no_model_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BackendConfig(models_dir=Path(tmp))
            fake_rt = FakeModelRuntime(available=True)
            mgr = ModelManager(cfg, runtimes={"llama_cpp": fake_rt}, memory_provider=lambda: self._make_memory(8192))
            svc = LocalAIService(cfg, model_manager=mgr)

            status = mgr.get_status()
            self.assertEqual(status["readiness"], "model_missing")
            self.assertTrue(status["offline_independent"])
            self.assertFalse(status["external_ai_required"])
            self.assertFalse(status["cloud_fallback_enabled"])

            # Never returns canned replies when model is not loaded.
            with self.assertRaises(ModelNotLoadedError) as ctx:
                svc.chat(message="What is 2 + 2?")
            self.assertEqual(ctx.exception.status_code, 503)
            self.assertFalse(ctx.exception.details.get("cloud_fallback_used"))

            # Conversation history was NOT mutated on failed call.
            self.assertEqual(svc.context_manager.list_sessions(), [])

    def test_load_chat_stream_and_unload_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            _write_fake_gguf(mdir / "qwen2.5-3b-instruct-q4_k_m.gguf", version=3, payload_bytes=4096)

            cfg = BackendConfig(models_dir=mdir, n_ctx=2048, n_threads=4)
            fake_rt = FakeModelRuntime(available=True, tokens=["Local ", "model ", "reply."])
            mgr = ModelManager(cfg, runtimes={"llama_cpp": fake_rt}, memory_provider=lambda: self._make_memory(8192))
            svc = LocalAIService(cfg, model_manager=mgr)

            self.assertEqual(mgr.get_status()["readiness"], "model_unloaded")

            loaded = mgr.load_model("qwen2.5-3b-instruct-q4_k_m.gguf", n_ctx=2048, n_threads=4)
            self.assertEqual(loaded.model_id, "qwen2.5-3b-instruct-q4_k_m.gguf")
            self.assertEqual(loaded.quantization, "Q4_K_M")
            self.assertEqual(mgr.get_status()["readiness"], "ready")

            resp = svc.chat(message="Explain recursion briefly.", session_id="demo-1")
            self.assertEqual(resp["reply"], "Local model reply.")
            self.assertTrue(resp["generated_by_local_model"])
            self.assertFalse(resp["cloud_fallback_used"])
            self.assertEqual(resp["session_id"], "demo-1")

            # Follow-up turn streams SSE frames and includes prior history.
            frames = list(svc.stream_chat_sse(message="Give an example.", session_id="demo-1"))
            self.assertTrue(frames[0].startswith("event: meta\n"))
            token_frames = [f for f in frames if f.startswith("event: token\n")]
            self.assertEqual(len(token_frames), 3)
            self.assertTrue(frames[-1].startswith("event: done\n"))
            done_payload = json.loads(frames[-1].split("data: ", 1)[1])
            self.assertEqual(done_payload["reply"], "Local model reply.")

            # Verify prompt sent to model contained system + turn1 user + turn1 assistant + turn2 user.
            assert fake_rt.last_request is not None
            roles = [m["role"] for m in fake_rt.last_request.messages]
            self.assertEqual(roles, ["system", "user", "assistant", "user"])

            self.assertTrue(mgr.unload_model())
            self.assertIsNone(mgr.get_loaded_model())
            self.assertFalse(mgr.unload_model())

    def test_memory_guardrail_blocks_low_ram_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            _write_fake_gguf(mdir / "model-q4_k_m.gguf", version=3, payload_bytes=4096)
            cfg = BackendConfig(models_dir=mdir, min_free_ram_mb=1024)
            fake_rt = FakeModelRuntime(available=True)
            mgr = ModelManager(cfg, runtimes={"llama_cpp": fake_rt}, memory_provider=lambda: self._make_memory(900))

            with self.assertRaises(InsufficientMemoryError):
                mgr.load_model("model-q4_k_m.gguf")

            loaded = mgr.load_model("model-q4_k_m.gguf", force=True)
            self.assertEqual(loaded.model_id, "model-q4_k_m.gguf")

    def test_load_missing_and_invalid_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp)
            (mdir / "corrupt.gguf").write_bytes(b"bad")
            cfg = BackendConfig(models_dir=mdir)
            fake_rt = FakeModelRuntime(available=True)
            mgr = ModelManager(cfg, runtimes={"llama_cpp": fake_rt}, memory_provider=lambda: self._make_memory(8192))

            with self.assertRaises(ModelNotFoundError):
                mgr.load_model("missing.gguf")
            with self.assertRaises(InvalidModelError):
                mgr.load_model("corrupt.gguf")
            with self.assertRaises(InvalidModelError):
                mgr.load_model("../escape.gguf")

    def test_context_window_trims_oldest_turns_first(self) -> None:
        cm = ConversationContextManager(default_system_prompt="You are JARVIS.")
        cm.create_session(session_id="trim-test")
        for i in range(10):
            cm.append_message("trim-test", "user", f"Old question #{i} " + ("x" * 300))
            cm.append_message("trim-test", "assistant", f"Old answer #{i} " + ("y" * 300))

        msgs, trimmed = cm.build_prompt_messages(
            "trim-test",
            n_ctx=512,
            reserve_output_tokens=128,
            extra_messages=[{"role": "user", "content": "Latest important question?"}],
        )
        self.assertTrue(trimmed)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[-1]["content"], "Latest important question?")
        self.assertLess(len(msgs), 10)


try:
    import fastapi  # type: ignore  # noqa: F401
    from fastapi.testclient import TestClient  # type: ignore
    from ai_backend.app import create_app

    _HAS_FASTAPI = True
except Exception:
    _HAS_FASTAPI = False


@unittest.skipUnless(_HAS_FASTAPI, "fastapi / httpx not installed in this environment")
class FastAPIRouteTests(unittest.TestCase):
    def test_health_and_unloaded_chat_return_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = BackendConfig(models_dir=Path(tmp))
            app = create_app(cfg)
            client = TestClient(app)

            r = client.get("/api/ai/health")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["offline_independent"])

            r_chat = client.post("/api/ai/chat", json={"message": "Hello"})
            self.assertEqual(r_chat.status_code, 503)
            self.assertEqual(r_chat.json()["error"]["code"], "MODEL_NOT_LOADED")


if __name__ == "__main__":
    unittest.main()
