"""Thread-safe lifecycle manager for local GGUF model loading and inference."""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Iterator, List, Optional

from .config import BackendConfig
from .memory_monitor import MemorySnapshot, estimate_model_ram_mb, get_memory_snapshot
from .model_registry import LocalModelInfo, ModelRegistry
from .runtime.base import (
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
from .runtime.central_inference_runtime import CentralInferenceRuntime
from .runtime.llama_cpp_runtime import LlamaCppRuntime
from .runtime.llama_server_runtime import LlamaServerRuntime
from .security import PathSecurityError, resolve_model_path


class ModelManager:
    """Coordinates model discovery, memory safety checks, loading, unloading, and inference."""

    def __init__(
        self,
        config: BackendConfig,
        *,
        registry: Optional[ModelRegistry] = None,
        runtimes: Optional[Dict[str, ModelRuntime]] = None,
        memory_provider: Callable[[], MemorySnapshot] = get_memory_snapshot,
    ) -> None:
        self.config = config
        self.registry = registry or ModelRegistry(config.models_dir, default_ctx=config.n_ctx)
        self.memory_provider = memory_provider
        self._runtimes: Dict[str, ModelRuntime] = runtimes or {
            "llama_cpp": LlamaCppRuntime(),
            "llama_server": LlamaServerRuntime(
                base_url=config.llama_server_url,
                timeout_sec=config.llama_server_timeout_sec,
            ),
            "central": CentralInferenceRuntime(
                endpoint_url=getattr(config, "central_ai_endpoint", ""),
                default_model=getattr(config, "central_ai_model", "qwen2.5-3b-instruct"),
                auth_token=getattr(config, "central_ai_auth_token", ""),
                timeout_sec=getattr(config, "central_ai_timeout_sec", 60.0),
                max_concurrent=getattr(config, "central_ai_max_concurrent", 4),
            ),
        }
        self._active_runtime_name: Optional[str] = None
        self._lifecycle_lock = threading.RLock()
        self._cancel_event: Optional[threading.Event] = None
        self._is_generating: bool = False

    def get_runtime_availabilities(self) -> Dict[str, RuntimeAvailability]:
        return {name: rt.check_availability() for name, rt in self._runtimes.items()}

    def get_active_runtime(self) -> Optional[ModelRuntime]:
        with self._lifecycle_lock:
            if self._active_runtime_name is None:
                return None
            return self._runtimes.get(self._active_runtime_name)

    def get_loaded_model(self) -> Optional[LoadedModelState]:
        rt = self.get_active_runtime()
        if rt is None or not rt.is_loaded():
            return None
        return rt.get_loaded_state()

    def is_generating(self) -> bool:
        return self._is_generating

    def cancel_active_generation(self) -> bool:
        ev = self._cancel_event
        if ev is not None and self._is_generating:
            ev.set()
            return True
        return False

    def list_local_models(self, n_ctx: Optional[int] = None) -> List[LocalModelInfo]:
        return self.registry.list_models(n_ctx=n_ctx or self.config.n_ctx)

    def _select_runtime(self, preferred: Optional[str] = None) -> ModelRuntime:
        choice = (preferred or self.config.runtime or "auto").strip().lower()
        avail = self.get_runtime_availabilities()

        if choice != "auto":
            rt = self._runtimes.get(choice)
            if rt is None:
                raise RuntimeUnavailableError(
                    f"Unknown inference runtime '{choice}'. Supported: {', '.join(self._runtimes.keys())}."
                )
            if not avail[choice].available:
                raise RuntimeUnavailableError(
                    avail[choice].reason or f"Requested runtime '{choice}' is not available.",
                    details={"runtime": choice},
                )
            return rt

        # Auto order: prefer in-process llama_cpp first, then loopback llama_server, then central gateway.
        for name in ("llama_cpp", "llama_server", "central", *self._runtimes.keys()):
            if name in self._runtimes and avail[name].available:
                return self._runtimes[name]

        reasons = {k: v.reason for k, v in avail.items()}
        raise RuntimeUnavailableError(
            "No local or central self-hosted inference runtime is available. "
            "Install 'llama-cpp-python', start 'llama-server', or configure CENTRAL_AI_ENDPOINT.",
            details={"runtimes": reasons},
        )

    def load_model(
        self,
        model_id: str,
        *,
        runtime: Optional[str] = None,
        n_ctx: Optional[int] = None,
        n_threads: Optional[int] = None,
        n_batch: Optional[int] = None,
        n_gpu_layers: Optional[int] = None,
        chat_format: Optional[str] = None,
        force: bool = False,
    ) -> LoadedModelState:
        """Validate, check memory headroom, and load a local GGUF model or attach a central runtime."""
        ctx = max(512, min(16384, n_ctx or self.config.n_ctx))
        threads = max(1, min(64, n_threads or self.config.n_threads))
        batch = max(32, min(2048, n_batch or self.config.n_batch))
        gpu_layers = max(0, min(200, n_gpu_layers if n_gpu_layers is not None else self.config.n_gpu_layers))

        with self._lifecycle_lock:
            target_rt = self._select_runtime(runtime)
            model_path = None
            quant: Optional[str] = None
            size_mb: Optional[float] = None

            if target_rt.name not in ("llama_server", "central"):
                try:
                    resolved = resolve_model_path(self.config.models_dir, model_id)
                except PathSecurityError as exc:
                    raise InvalidModelError(str(exc), details={"model_id": model_id}) from exc

                if not resolved.exists() or not resolved.is_file():
                    raise ModelNotFoundError(
                        f"Model '{model_id}' was not found inside {self.config.models_dir}.",
                        details={"model_id": model_id, "models_dir": str(self.config.models_dir)},
                    )

                info = self.registry.get_model(model_id, n_ctx=ctx)
                if info is None or not info.gguf_valid:
                    raise InvalidModelError(
                        f"File '{model_id}' is not a valid GGUF model: {info.gguf_error if info else 'unknown error'}",
                        details={"model_id": model_id},
                    )

                mem = self.memory_provider()
                estimated_ram = estimate_model_ram_mb(info.size_bytes, n_ctx=ctx)
                if (
                    not force
                    and mem.source != "unavailable"
                    and mem.available_mb > 0
                    and (mem.available_mb - estimated_ram) < self.config.min_free_ram_mb
                ):
                    # Account for RAM held by an already-loaded model we are about to unload.
                    current = self.get_loaded_model()
                    reclaimable = (current.size_mb or 0.0) if current else 0.0
                    if ((mem.available_mb + reclaimable) - estimated_ram) < self.config.min_free_ram_mb:
                        raise InsufficientMemoryError(
                            f"Insufficient free RAM to safely load '{model_id}'. "
                            f"Estimated need: {estimated_ram:.0f} MB, available: {mem.available_mb:.0f} MB "
                            f"(minimum safety margin: {self.config.min_free_ram_mb} MB). "
                            f"Use a smaller quantization, reduce n_ctx, or pass force=true.",
                            details={
                                "model_id": model_id,
                                "estimated_ram_mb": estimated_ram,
                                "available_mb": mem.available_mb,
                                "min_free_ram_mb": self.config.min_free_ram_mb,
                            },
                        )

                model_path = resolved
                quant = info.quantization
                size_mb = info.size_mb
                canonical_id = info.id
            else:
                default_id = (
                    getattr(self.config, "central_ai_model", "central-open-weight")
                    if target_rt.name == "central"
                    else "llama-server-active"
                )
                canonical_id = model_id.strip() or default_id

            # Unload any previously active runtime before loading the new model.
            if self._active_runtime_name and self._active_runtime_name != target_rt.name:
                prev = self._runtimes.get(self._active_runtime_name)
                if prev is not None and prev.is_loaded():
                    prev.unload_model()

            options = ModelLoadOptions(
                model_id=canonical_id,
                model_path=model_path,
                n_ctx=ctx,
                n_threads=threads,
                n_batch=batch,
                n_gpu_layers=gpu_layers,
                use_mmap=self.config.use_mmap,
                use_mlock=self.config.use_mlock,
                chat_format=chat_format,
            )
            loaded = target_rt.load_model(options)
            self._active_runtime_name = target_rt.name

            # Enrich quantization & size metadata when available.
            if quant is not None or size_mb is not None:
                loaded = LoadedModelState(
                    runtime_name=loaded.runtime_name,
                    model_id=loaded.model_id,
                    model_path=loaded.model_path,
                    n_ctx=loaded.n_ctx,
                    n_threads=loaded.n_threads,
                    n_batch=loaded.n_batch,
                    n_gpu_layers=loaded.n_gpu_layers,
                    loaded_at=loaded.loaded_at,
                    load_duration_ms=loaded.load_duration_ms,
                    size_mb=size_mb if size_mb is not None else loaded.size_mb,
                    quantization=quant if quant is not None else loaded.quantization,
                )
            return loaded

    def unload_model(self) -> bool:
        with self._lifecycle_lock:
            self.cancel_active_generation()
            rt = self.get_active_runtime()
            if rt is None:
                return False
            released = rt.unload_model()
            self._active_runtime_name = None
            return released

    def _require_loaded_runtime(self) -> ModelRuntime:
        rt = self.get_active_runtime()
        if rt is None or not rt.is_loaded():
            local_models = self.list_local_models()
            valid_ids = [m.id for m in local_models if m.gguf_valid]
            if valid_ids:
                hint = f"Discovered local model(s): {', '.join(valid_ids[:3])}. Load one via POST /api/ai/models/load."
            else:
                hint = (
                    f"No valid .gguf model files found in {self.config.models_dir}. "
                    "Place a quantized GGUF model (e.g., qwen2.5-3b-instruct-q4_k_m.gguf) "
                    "there and load it via POST /api/ai/models/load."
                )
            raise ModelNotLoadedError(
                f"Local AI model is not loaded. {hint}",
                details={
                    "models_dir": str(self.config.models_dir),
                    "available_models": valid_ids,
                    "offline_only": True,
                    "cloud_fallback_used": False,
                },
            )
        return rt

    def generate(self, request: GenerationRequest) -> GenerationResult:
        rt = self._require_loaded_runtime()
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self._is_generating = True
        try:
            return rt.generate(request, cancel_event=cancel_ev)
        finally:
            self._is_generating = False
            self._cancel_event = None

    def stream_generate(self, request: GenerationRequest) -> Iterator[StreamChunk]:
        rt = self._require_loaded_runtime()
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self._is_generating = True
        try:
            yield from rt.stream_generate(request, cancel_event=cancel_ev)
        finally:
            self._is_generating = False
            self._cancel_event = None

    def get_status(self) -> Dict[str, Any]:
        avail = {k: v.to_dict() for k, v in self.get_runtime_availabilities().items()}
        local_models = self.list_local_models()
        loaded = self.get_loaded_model()
        mem = self.memory_provider()

        if loaded is not None:
            readiness = "ready"
            message = f"Local model '{loaded.model_id}' is loaded on runtime '{loaded.runtime_name}'."
        elif not any(v["available"] for v in avail.values()):
            readiness = "runtime_missing"
            message = (
                "No local inference runtime detected. Install llama-cpp-python "
                "or start a local llama-server on 127.0.0.1."
            )
        elif not any(m.gguf_valid for m in local_models):
            readiness = "model_missing"
            message = (
                f"Runtime is ready, but no valid .gguf model was found in {self.config.models_dir}."
            )
        else:
            readiness = "model_unloaded"
            message = "Local .gguf model(s) detected. Call POST /api/ai/models/load to load one."

        return {
            "readiness": readiness,
            "message": message,
            "offline_independent": True,
            "external_ai_required": False,
            "cloud_fallback_enabled": False,
            "is_generating": self._is_generating,
            "models_dir": str(self.config.models_dir),
            "configured_runtime": self.config.runtime,
            "default_context_length": self.config.n_ctx,
            "default_threads": self.config.n_threads,
            "loaded_model": loaded.to_dict() if loaded else None,
            "discovered_models_count": len(local_models),
            "valid_models_count": sum(1 for m in local_models if m.gguf_valid),
            "runtimes": avail,
            "memory": mem.to_dict(),
        }
