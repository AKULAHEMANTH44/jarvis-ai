"""Private self-hosted central inference runtime adapter (Phase 17).

Connects from the backend ONLY to an operator-controlled internal inference server
(such as a private ``llama-server`` / OpenAI-compatible Open-Weight cluster) via
``CENTRAL_AI_ENDPOINT``. Internal credentials and URLs are never sent to browser JS.
"""

from __future__ import annotations

import ipaddress
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, Optional
from urllib.parse import urlparse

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

BLOCKED_METADATA_HOSTS = frozenset({"169.254.169.254", "metadata.google.internal"})


def validate_central_endpoint(raw_url: str) -> str:
    """Validate that CENTRAL_AI_ENDPOINT is an HTTP/HTTPS URL and never cloud metadata."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ValueError("CENTRAL_AI_ENDPOINT cannot be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("CENTRAL_AI_ENDPOINT must use http:// or https://.")
    if parsed.username or parsed.password:
        raise ValueError("CENTRAL_AI_ENDPOINT must not contain embedded URL credentials.")
    host = (parsed.hostname or "").lower()
    if not host or host in BLOCKED_METADATA_HOSTS:
        raise ValueError("CENTRAL_AI_ENDPOINT targets a blocked host.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local:
            raise ValueError("CENTRAL_AI_ENDPOINT cannot target link-local addresses.")
    except ValueError as exc:
        if "link-local" in str(exc):
            raise
    return cleaned.rstrip("/")


class CentralInferenceRuntime(ModelRuntime):
    """Server-side gateway runtime connecting to the project owner's self-hosted model server."""

    name = "central"

    def __init__(
        self,
        endpoint_url: str = "",
        *,
        default_model: str = "qwen2.5-3b-instruct",
        auth_token: str = "",
        timeout_sec: float = 60.0,
        max_concurrent: int = 4,
    ) -> None:
        self.endpoint_url = validate_central_endpoint(endpoint_url) if endpoint_url.strip() else ""
        self.default_model = default_model.strip() or "qwen2.5-3b-instruct"
        self._auth_token = auth_token.strip()
        self.timeout_sec = max(3.0, min(600.0, float(timeout_sec)))
        self.max_concurrent = max(1, min(64, int(max_concurrent)))
        self._semaphore = threading.BoundedSemaphore(self.max_concurrent)
        self._state: Optional[LoadedModelState] = None
        self._lock = threading.Lock()
        self._last_model_version: Optional[str] = None

    def _headers(self, accept: str = "application/json") -> Dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": accept,
        }
        if self._auth_token:
            hdrs["Authorization"] = f"Bearer {self._auth_token}"
        return hdrs

    def check_availability(self) -> RuntimeAvailability:
        if not self.endpoint_url:
            return RuntimeAvailability(
                name=self.name,
                available=False,
                reason="CENTRAL_AI_ENDPOINT is not configured on the server.",
            )

        health_url = f"{self.endpoint_url}/health"
        req = urllib.request.Request(health_url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                if 200 <= resp.status < 300:
                    raw = resp.read(8192).decode("utf-8", errors="replace")
                    try:
                        parsed = json.loads(raw) if raw.strip() else {}
                        if isinstance(parsed, dict) and parsed.get("model"):
                            self._last_model_version = str(parsed["model"])
                    except json.JSONDecodeError:
                        pass
                    return RuntimeAvailability(
                        name=self.name,
                        available=True,
                        version=self._last_model_version or self.default_model,
                        endpoint="[redacted-central-endpoint]",
                    )
                return RuntimeAvailability(
                    name=self.name,
                    available=False,
                    reason=f"Central model server returned HTTP {resp.status}.",
                )
        except Exception as exc:
            return RuntimeAvailability(
                name=self.name,
                available=False,
                reason=f"Central model server is unreachable ({exc.__class__.__name__}).",
            )

    def is_loaded(self) -> bool:
        return bool(self.endpoint_url) and self._state is not None

    def get_loaded_state(self) -> Optional[LoadedModelState]:
        return self._state

    def load_model(self, options: ModelLoadOptions) -> LoadedModelState:
        avail = self.check_availability()
        if not avail.available:
            raise RuntimeUnavailableError(
                avail.reason or "Central self-hosted model server is unavailable.",
                details={"runtime": self.name},
            )
        with self._lock:
            model_id = (options.model_id or self.default_model).strip() or self.default_model
            self._state = LoadedModelState(
                runtime_name=self.name,
                model_id=model_id,
                model_path=None,
                n_ctx=options.n_ctx,
                n_threads=options.n_threads,
                n_batch=options.n_batch,
                n_gpu_layers=0,
                loaded_at=time.time(),
                load_duration_ms=0.0,
                quantization=self._last_model_version,
            )
            return self._state

    def unload_model(self) -> bool:
        with self._lock:
            was = self._state is not None
            self._state = None
            return was

    def _build_payload(self, request: GenerationRequest, stream: bool) -> bytes:
        body: Dict[str, Any] = {
            "model": self._state.model_id if self._state else self.default_model,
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
                "Central inference model is not attached. Verify CENTRAL_AI_ENDPOINT health first."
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
        if self._state is None or not self.endpoint_url:
            raise ModelNotLoadedError(
                "Central self-hosted inference model is unavailable."
            )
        acquired = self._semaphore.acquire(timeout=2.0)
        if not acquired:
            raise RuntimeUnavailableError(
                "Central AI inference queue is at maximum concurrent capacity. Please retry shortly.",
                details={"max_concurrent": self.max_concurrent},
            )
        try:
            url = f"{self.endpoint_url}/v1/chat/completions"
            payload = self._build_payload(request, stream=True)
            req = urllib.request.Request(
                url,
                data=payload,
                headers=self._headers(accept="text/event-stream"),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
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
                f"Central model server connection failed: {exc.reason}",
                details={"runtime": self.name},
            ) from exc
        except LocalAIBackendError:
            raise
        except Exception as exc:
            raise LocalAIBackendError(
                f"Central inference error: {exc}",
                details={"runtime": self.name},
            ) from exc
        finally:
            self._semaphore.release()
