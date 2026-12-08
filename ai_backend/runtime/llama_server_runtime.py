"""Loopback-only HTTP adapter for a local ``llama.cpp`` ``llama-server`` process.

Useful on Windows/Linux machines where prebuilt ``llama-server`` binaries are
already running on ``127.0.0.1:8080`` (for example, when a user does not want to
compile C++ wheels for ``llama-cpp-python``). Strictly rejects non-loopback URLs
so prompts can NEVER leave the user's machine.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, Optional

from ..security import validate_loopback_endpoint
from .base import (
    GenerationRequest,
    GenerationResult,
    LoadedModelState,
    LocalAIBackendError,
    ModelLoadOptions,
    ModelNotLoadedError,
    ModelRuntime,
    RuntimeAvailability,
    RuntimeUnavailableError,
    StreamChunk,
)


class LlamaServerRuntime(ModelRuntime):
    """Connects strictly to a localhost OpenAI-compatible ``llama-server``."""

    name = "llama_server"

    def __init__(self, base_url: str = "http://127.0.0.1:8080", timeout_sec: float = 120.0) -> None:
        self.base_url = validate_loopback_endpoint(base_url)
        self.timeout_sec = max(5.0, timeout_sec)
        self._state: Optional[LoadedModelState] = None
        self._lock = threading.Lock()

    def check_availability(self) -> RuntimeAvailability:
        health_url = f"{self.base_url}/health"
        req = urllib.request.Request(health_url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                if resp.status == 200:
                    return RuntimeAvailability(
                        name=self.name,
                        available=True,
                        endpoint=self.base_url,
                    )
                return RuntimeAvailability(
                    name=self.name,
                    available=False,
                    endpoint=self.base_url,
                    reason=f"Local llama-server responded with HTTP {resp.status}.",
                )
        except Exception as exc:
            return RuntimeAvailability(
                name=self.name,
                available=False,
                endpoint=self.base_url,
                reason=f"No local llama-server listening at {self.base_url} ({exc.__class__.__name__}).",
            )

    def is_loaded(self) -> bool:
        return self._state is not None

    def get_loaded_state(self) -> Optional[LoadedModelState]:
        return self._state

    def load_model(self, options: ModelLoadOptions) -> LoadedModelState:
        avail = self.check_availability()
        if not avail.available:
            raise RuntimeUnavailableError(
                avail.reason or f"Local llama-server is unreachable at {self.base_url}.",
                details={"runtime": self.name, "endpoint": self.base_url},
            )
        with self._lock:
            self._state = LoadedModelState(
                runtime_name=self.name,
                model_id=options.model_id or "llama-server-active",
                model_path=str(options.model_path) if options.model_path else None,
                n_ctx=options.n_ctx,
                n_threads=options.n_threads,
                n_batch=options.n_batch,
                n_gpu_layers=options.n_gpu_layers,
                loaded_at=time.time(),
                load_duration_ms=0.0,
            )
            return self._state

    def unload_model(self) -> bool:
        with self._lock:
            was_loaded = self._state is not None
            self._state = None
            return was_loaded

    def _build_payload(self, request: GenerationRequest, stream: bool) -> bytes:
        body: Dict[str, Any] = {
            "model": self._state.model_id if self._state else "local-model",
            "messages": request.messages,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "top_p": request.top_p,
            "repeat_penalty": request.repeat_penalty,
            "stream": stream,
        }
        if request.stop:
            body["stop"] = request.stop
        if request.seed is not None:
            body["seed"] = request.seed
        return json.dumps(body).encode("utf-8")

    def generate(
        self,
        request: GenerationRequest,
        cancel_event: Optional[threading.Event] = None,
    ) -> GenerationResult:
        if self._state is None:
            raise ModelNotLoadedError(
                "No local llama-server model attached. Attach via POST /api/ai/models/load."
            )
        started = time.perf_counter()
        chunks = []
        finish_reason = "stop"
        prompt_tokens: Optional[int] = None
        completion_tokens: Optional[int] = None
        total_tokens: Optional[int] = None

        for chunk in self.stream_generate(request, cancel_event=cancel_event):
            if chunk.delta:
                chunks.append(chunk.delta)
            if chunk.finish_reason:
                finish_reason = chunk.finish_reason
            if chunk.prompt_tokens is not None:
                prompt_tokens = chunk.prompt_tokens
            if chunk.completion_tokens is not None:
                completion_tokens = chunk.completion_tokens
            if chunk.total_tokens is not None:
                total_tokens = chunk.total_tokens

        duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
        tok_count = completion_tokens if completion_tokens is not None else len(chunks)
        tps = round(tok_count / (duration_ms / 1000.0), 2) if duration_ms > 0 and tok_count > 0 else None
        return GenerationResult(
            text="".join(chunks),
            model_id=self._state.model_id,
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
        if self._state is None:
            raise ModelNotLoadedError(
                "No local llama-server model attached. Attach via POST /api/ai/models/load."
            )
        url = f"{self.base_url}/v1/chat/completions"
        payload = self._build_payload(request, stream=True)
        http_req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_req, timeout=self.timeout_sec) as resp:
                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        yield StreamChunk(delta="", finish_reason="cancelled")
                        return
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        return
                    try:
                        event = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = event.get("choices") or []
                    usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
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
        except urllib.error.URLError as exc:
            raise RuntimeUnavailableError(
                f"Lost connection to local llama-server at {self.base_url}: {exc.reason}",
                details={"endpoint": self.base_url},
            ) from exc
        except Exception as exc:
            raise LocalAIBackendError(
                f"Local llama-server inference failed: {exc}",
                details={"endpoint": self.base_url},
            ) from exc
