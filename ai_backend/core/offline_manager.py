"""Explicit offline-first runtime mode manager for Phase 10 Local AI Brain."""

from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Any, Dict, Optional


class OfflineBrainMode(str, Enum):
    LOCAL_MODEL_READY = "LOCAL_MODEL_READY"
    LOCAL_MODEL_NOT_INSTALLED = "LOCAL_MODEL_NOT_INSTALLED"
    LOCAL_MODEL_LOADING = "LOCAL_MODEL_LOADING"
    LOCAL_MODEL_UNAVAILABLE = "LOCAL_MODEL_UNAVAILABLE"
    LOCAL_MODEL_ERROR = "LOCAL_MODEL_ERROR"


class OfflineStateManager:
    """Tracks authoritative offline AI brain state without silent cloud fallback."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loading: bool = False
        self._loading_model_id: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_error_at: Optional[float] = None
        self._cloud_fallback_allowed: bool = False

    def set_loading(self, model_id: str) -> None:
        with self._lock:
            self._loading = True
            self._loading_model_id = model_id
            self._last_error = None

    def clear_loading(self) -> None:
        with self._lock:
            self._loading = False
            self._loading_model_id = None

    def record_error(self, message: str) -> None:
        with self._lock:
            self._loading = False
            self._loading_model_id = None
            self._last_error = message
            self._last_error_at = time.time()

    def clear_error(self) -> None:
        with self._lock:
            self._last_error = None
            self._last_error_at = None

    def evaluate_mode(
        self,
        *,
        is_model_loaded: bool,
        has_any_runtime: bool,
        valid_models_count: int,
    ) -> Dict[str, Any]:
        with self._lock:
            if self._loading:
                mode = OfflineBrainMode.LOCAL_MODEL_LOADING
                detail = f"Loading local GGUF model '{self._loading_model_id}' into CPU memory..."
            elif self._last_error and not is_model_loaded:
                mode = OfflineBrainMode.LOCAL_MODEL_ERROR
                detail = self._last_error
            elif is_model_loaded:
                mode = OfflineBrainMode.LOCAL_MODEL_READY
                detail = "Local language model is loaded and serving offline requests."
            elif not has_any_runtime:
                mode = OfflineBrainMode.LOCAL_MODEL_UNAVAILABLE
                detail = (
                    "No local inference runtime detected. Install llama-cpp-python or start a "
                    "loopback llama-server on 127.0.0.1. Deterministic device tools remain usable."
                )
            elif valid_models_count == 0:
                mode = OfflineBrainMode.LOCAL_MODEL_NOT_INSTALLED
                detail = (
                    "No valid .gguf model file is installed in models_dir. Place a quantized GGUF "
                    "model (e.g. qwen2.5-3b-instruct-q4_k_m.gguf) manually and load it. "
                    "JARVIS will NOT substitute hardcoded replies or silently call cloud APIs."
                )
            else:
                mode = OfflineBrainMode.LOCAL_MODEL_UNAVAILABLE
                detail = (
                    f"{valid_models_count} local GGUF model(s) discovered on disk, none currently loaded. "
                    "Load a model to enable local natural-language generation."
                )

            return {
                "mode": mode.value,
                "detail": detail,
                "offline_first": True,
                "cloud_fallback_allowed": self._cloud_fallback_allowed,
                "loading_model_id": self._loading_model_id,
                "last_error": self._last_error,
                "last_error_at": self._last_error_at,
                "deterministic_tools_available": True,
            }
