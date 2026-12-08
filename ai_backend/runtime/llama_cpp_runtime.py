"""In-process CPU GGUF inference runtime backed by ``llama-cpp-python``."""

from __future__ import annotations

import gc
import threading
import time
from typing import Any, Dict, Iterator, Optional

from .base import (
    GenerationRequest,
    GenerationResult,
    InvalidModelError,
    LoadedModelState,
    LocalAIBackendError,
    ModelLoadOptions,
    ModelNotLoadedError,
    ModelRuntime,
    RuntimeAvailability,
    RuntimeUnavailableError,
    StreamChunk,
)


def _import_llama_cpp() -> tuple[Optional[Any], Optional[str], Optional[str]]:
    try:
        import llama_cpp  # type: ignore

        version = getattr(llama_cpp, "__version__", "unknown")
        return llama_cpp, str(version), None
    except ImportError as exc:
        return (
            None,
            None,
            f"llama-cpp-python is not installed ({exc}). Install via: pip install llama-cpp-python",
        )
    except Exception as exc:  # pragma: no cover - e.g. missing native DLL/shared lib
        return None, None, f"Failed to initialize llama-cpp-python: {exc}"


class LlamaCppRuntime(ModelRuntime):
    """Loads and runs quantized ``.gguf`` models locally on CPU via ``llama.cpp``."""

    name = "llama_cpp"

    def __init__(self) -> None:
        self._llm: Optional[Any] = None
        self._state: Optional[LoadedModelState] = None
        self._op_lock = threading.Lock()

    def check_availability(self) -> RuntimeAvailability:
        mod, version, reason = _import_llama_cpp()
        return RuntimeAvailability(
            name=self.name,
            available=mod is not None,
            version=version,
            reason=reason,
        )

    def is_loaded(self) -> bool:
        return self._llm is not None and self._state is not None

    def get_loaded_state(self) -> Optional[LoadedModelState]:
        return self._state

    def load_model(self, options: ModelLoadOptions) -> LoadedModelState:
        mod, _, reason = _import_llama_cpp()
        if mod is None:
            raise RuntimeUnavailableError(
                reason or "llama-cpp-python runtime is unavailable.",
                details={"runtime": self.name},
            )
        if options.model_path is None or not options.model_path.exists():
            raise InvalidModelError(
                f"Model file does not exist: {options.model_id}",
                details={"model_id": options.model_id},
            )

        with self._op_lock:
            if self._llm is not None:
                self._release_unlocked()

            started = time.perf_counter()
            kwargs: Dict[str, Any] = {
                "model_path": str(options.model_path),
                "n_ctx": options.n_ctx,
                "n_threads": options.n_threads,
                "n_batch": options.n_batch,
                "n_gpu_layers": options.n_gpu_layers,
                "use_mmap": options.use_mmap,
                "use_mlock": options.use_mlock,
                "verbose": False,
            }
            if options.chat_format:
                kwargs["chat_format"] = options.chat_format

            try:
                self._llm = mod.Llama(**kwargs)
            except Exception as exc:
                self._llm = None
                self._state = None
                raise LocalAIBackendError(
                    f"Failed to load GGUF model '{options.model_id}': {exc}",
                    details={"model_id": options.model_id, "runtime": self.name},
                ) from exc

            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
            size_mb = round(options.model_path.stat().st_size / (1024 * 1024), 2)
            self._state = LoadedModelState(
                runtime_name=self.name,
                model_id=options.model_id,
                model_path=str(options.model_path),
                n_ctx=options.n_ctx,
                n_threads=options.n_threads,
                n_batch=options.n_batch,
                n_gpu_layers=options.n_gpu_layers,
                loaded_at=time.time(),
                load_duration_ms=elapsed_ms,
                size_mb=size_mb,
            )
            return self._state

    def unload_model(self) -> bool:
        with self._op_lock:
            return self._release_unlocked()

    def _release_unlocked(self) -> bool:
        if self._llm is None:
            self._state = None
            return False
        close_fn = getattr(self._llm, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass
        self._llm = None
        self._state = None
        gc.collect()
        return True

    def generate(
        self,
        request: GenerationRequest,
        cancel_event: Optional[threading.Event] = None,
    ) -> GenerationResult:
        with self._op_lock:
            if self._llm is None or self._state is None:
                raise ModelNotLoadedError(
                    "No local GGUF model is currently loaded. Load a model via POST /api/ai/models/load."
                )
            llm = self._llm
            state = self._state

            started = time.perf_counter()
            chunks = []
            finish_reason = "stop"
            prompt_tokens: Optional[int] = None
            completion_tokens: Optional[int] = None
            total_tokens: Optional[int] = None

            kwargs: Dict[str, Any] = {
                "messages": request.messages,
                "max_tokens": request.max_tokens,
                "temperature": request.temperature,
                "top_p": request.top_p,
                "repeat_penalty": request.repeat_penalty,
                "stream": True,
            }
            if request.stop:
                kwargs["stop"] = request.stop
            if request.seed is not None:
                kwargs["seed"] = request.seed

            stream_iter = llm.create_chat_completion(**kwargs)
            emitted_chunks = 0
            for item in stream_iter:
                if cancel_event is not None and cancel_event.is_set():
                    finish_reason = "cancelled"
                    break
                choices = item.get("choices") or []
                if choices:
                    delta_text = (choices[0].get("delta") or {}).get("content") or ""
                    if delta_text:
                        chunks.append(delta_text)
                        emitted_chunks += 1
                    fr = choices[0].get("finish_reason")
                    if fr:
                        finish_reason = str(fr)
                usage = item.get("usage")
                if isinstance(usage, dict):
                    prompt_tokens = usage.get("prompt_tokens")
                    completion_tokens = usage.get("completion_tokens")
                    total_tokens = usage.get("total_tokens")

            duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
            tok_count = completion_tokens if completion_tokens is not None else emitted_chunks
            tps = round(tok_count / (duration_ms / 1000.0), 2) if duration_ms > 0 and tok_count > 0 else None

            return GenerationResult(
                text="".join(chunks),
                model_id=state.model_id,
                runtime_name=self.name,
                finish_reason=finish_reason,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                duration_ms=duration_ms,
                tokens_per_second=tps,
            )

    def stream_generate(
        self,
        request: GenerationRequest,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[StreamChunk]:
        with self._op_lock:
            if self._llm is None or self._state is None:
                raise ModelNotLoadedError(
                    "No local GGUF model is currently loaded. Load a model via POST /api/ai/models/load."
                )
            llm = self._llm

            kwargs: Dict[str, Any] = {
                "messages": request.messages,
                "max_tokens": request.max_tokens,
                "temperature": request.temperature,
                "top_p": request.top_p,
                "repeat_penalty": request.repeat_penalty,
                "stream": True,
            }
            if request.stop:
                kwargs["stop"] = request.stop
            if request.seed is not None:
                kwargs["seed"] = request.seed

            stream_iter = llm.create_chat_completion(**kwargs)
            for item in stream_iter:
                if cancel_event is not None and cancel_event.is_set():
                    yield StreamChunk(delta="", finish_reason="cancelled")
                    return
                choices = item.get("choices") or []
                usage = item.get("usage") if isinstance(item.get("usage"), dict) else {}
                delta_text = ""
                finish_reason: Optional[str] = None
                if choices:
                    delta_text = (choices[0].get("delta") or {}).get("content") or ""
                    fr = choices[0].get("finish_reason")
                    finish_reason = str(fr) if fr else None

                if delta_text or finish_reason or usage:
                    yield StreamChunk(
                        delta=delta_text,
                        finish_reason=finish_reason,
                        prompt_tokens=usage.get("prompt_tokens"),
                        completion_tokens=usage.get("completion_tokens"),
                        total_tokens=usage.get("total_tokens"),
                    )
