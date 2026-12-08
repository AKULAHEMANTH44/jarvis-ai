"""Central intelligence facade for Phase 2 local language model chat & streaming.

IMPORTANT: This service NEVER substitutes predefined/canned rule-based replies
when a local language model is unavailable. If no model is loaded, it raises
``ModelNotLoadedError`` (mapped to HTTP 503) with clear setup diagnostics.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterator, List, Optional

from .config import BackendConfig
from .context_manager import ConversationContextManager
from .model_manager import ModelManager
from .runtime.base import GenerationRequest, LocalAIBackendError


def format_sse(event: str, data: Dict[str, Any]) -> str:
    """Format a Server-Sent Events (SSE) frame."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class LocalAIService:
    """Coordinates conversation context and local LLM inference."""

    def __init__(
        self,
        config: BackendConfig,
        model_manager: Optional[ModelManager] = None,
        context_manager: Optional[ConversationContextManager] = None,
    ) -> None:
        self.config = config
        self.model_manager = model_manager or ModelManager(config)
        self.context_manager = context_manager or ConversationContextManager(
            default_system_prompt=config.system_prompt,
            max_sessions=config.max_sessions,
            max_messages_per_session=config.max_session_messages,
        )

    def _validate_message_text(self, text: str) -> str:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Prompt message must not be empty.")
        if len(cleaned) > self.config.max_prompt_chars:
            raise ValueError(
                f"Prompt exceeds maximum length of {self.config.max_prompt_chars} characters."
            )
        return cleaned

    def _clamp_generation_params(
        self,
        *,
        max_tokens: Optional[int],
        temperature: Optional[float],
        top_p: Optional[float],
        repeat_penalty: Optional[float],
        stop: Optional[List[str]],
    ) -> Dict[str, Any]:
        mt = self.config.default_max_tokens if max_tokens is None else max_tokens
        mt = max(1, min(self.config.max_allowed_tokens, int(mt)))
        temp = self.config.default_temperature if temperature is None else float(temperature)
        temp = max(0.0, min(2.0, temp))
        tp = self.config.default_top_p if top_p is None else float(top_p)
        tp = max(0.05, min(1.0, tp))
        rp = self.config.default_repeat_penalty if repeat_penalty is None else float(repeat_penalty)
        rp = max(0.8, min(2.0, rp))
        clean_stop = [s for s in (stop or []) if isinstance(s, str) and s][:8]
        return {
            "max_tokens": mt,
            "temperature": temp,
            "top_p": tp,
            "repeat_penalty": rp,
            "stop": clean_stop,
        }

    def chat(
        self,
        *,
        message: str,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context_blocks: Optional[List[str]] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        repeat_penalty: Optional[float] = None,
        stop: Optional[List[str]] = None,
        seed: Optional[int] = None,
        save_to_session: bool = True,
    ) -> Dict[str, Any]:
        """Run a full synchronous local LLM chat turn."""
        user_text = self._validate_message_text(message)
        params = self._clamp_generation_params(
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            repeat_penalty=repeat_penalty,
            stop=stop,
        )

        # Ensure a real local model is loaded BEFORE mutating conversation history.
        loaded = self.model_manager.get_loaded_model()
        if loaded is None:
            # Triggers structured ModelNotLoadedError with discovery details.
            self.model_manager._require_loaded_runtime()
            raise RuntimeError("Unreachable")  # pragma: no cover

        effective_system = system_prompt.strip() if system_prompt and system_prompt.strip() else None
        if context_blocks:
            joined = "\n\n".join(b.strip() for b in context_blocks if b and b.strip())
            if joined:
                base_sys = effective_system or self.config.system_prompt
                effective_system = f"{base_sys}\n\n[RETRIEVED LOCAL CONTEXT]\n{joined}"

        session = self.context_manager.get_or_create_session(
            session_id=session_id,
            system_prompt=effective_system,
        )

        extra = [{"role": "user", "content": user_text}]
        prompt_messages, was_trimmed = self.context_manager.build_prompt_messages(
            session.session_id,
            n_ctx=loaded.n_ctx,
            reserve_output_tokens=params["max_tokens"],
            extra_messages=extra,
        )

        req = GenerationRequest(
            messages=prompt_messages,
            max_tokens=params["max_tokens"],
            temperature=params["temperature"],
            top_p=params["top_p"],
            repeat_penalty=params["repeat_penalty"],
            stop=params["stop"],
            seed=seed,
        )
        result = self.model_manager.generate(req)

        if save_to_session:
            self.context_manager.append_message(session.session_id, "user", user_text)
            self.context_manager.append_message(
                session.session_id,
                "assistant",
                result.text,
                metadata={
                    "model_id": result.model_id,
                    "runtime": result.runtime_name,
                    "finish_reason": result.finish_reason,
                    "duration_ms": result.duration_ms,
                },
            )

        return {
            "session_id": session.session_id,
            "reply": result.text,
            "model_id": result.model_id,
            "runtime": result.runtime_name,
            "finish_reason": result.finish_reason,
            "context_trimmed": was_trimmed,
            "usage": {
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "total_tokens": result.total_tokens,
            },
            "metrics": {
                "duration_ms": result.duration_ms,
                "tokens_per_second": result.tokens_per_second,
            },
            "generated_by_local_model": True,
            "cloud_fallback_used": False,
        }

    def stream_chat_sse(
        self,
        *,
        message: str,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        context_blocks: Optional[List[str]] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        repeat_penalty: Optional[float] = None,
        stop: Optional[List[str]] = None,
        seed: Optional[int] = None,
        save_to_session: bool = True,
    ) -> Iterator[str]:
        """Yield SSE frames (``meta``, ``token``, ``done``, or ``error``) from the local model."""
        user_text = self._validate_message_text(message)
        params = self._clamp_generation_params(
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            repeat_penalty=repeat_penalty,
            stop=stop,
        )

        loaded = self.model_manager.get_loaded_model()
        if loaded is None:
            self.model_manager._require_loaded_runtime()
            return  # pragma: no cover

        effective_system = system_prompt.strip() if system_prompt and system_prompt.strip() else None
        if context_blocks:
            joined = "\n\n".join(b.strip() for b in context_blocks if b and b.strip())
            if joined:
                base_sys = effective_system or self.config.system_prompt
                effective_system = f"{base_sys}\n\n[RETRIEVED LOCAL CONTEXT]\n{joined}"

        session = self.context_manager.get_or_create_session(
            session_id=session_id,
            system_prompt=effective_system,
        )

        prompt_messages, was_trimmed = self.context_manager.build_prompt_messages(
            session.session_id,
            n_ctx=loaded.n_ctx,
            reserve_output_tokens=params["max_tokens"],
            extra_messages=[{"role": "user", "content": user_text}],
        )

        req = GenerationRequest(
            messages=prompt_messages,
            max_tokens=params["max_tokens"],
            temperature=params["temperature"],
            top_p=params["top_p"],
            repeat_penalty=params["repeat_penalty"],
            stop=params["stop"],
            seed=seed,
        )

        yield format_sse(
            "meta",
            {
                "session_id": session.session_id,
                "model_id": loaded.model_id,
                "runtime": loaded.runtime_name,
                "context_trimmed": was_trimmed,
                "generated_by_local_model": True,
                "cloud_fallback_used": False,
            },
        )

        started = time.perf_counter()
        accumulated: List[str] = []
        finish_reason = "stop"
        prompt_tokens: Optional[int] = None
        completion_tokens: Optional[int] = None
        total_tokens: Optional[int] = None

        try:
            for chunk in self.model_manager.stream_generate(req):
                if chunk.delta:
                    accumulated.append(chunk.delta)
                    yield format_sse("token", {"delta": chunk.delta})
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason
                if chunk.prompt_tokens is not None:
                    prompt_tokens = chunk.prompt_tokens
                if chunk.completion_tokens is not None:
                    completion_tokens = chunk.completion_tokens
                if chunk.total_tokens is not None:
                    total_tokens = chunk.total_tokens
        except LocalAIBackendError as exc:
            yield format_sse(
                "error",
                {"code": exc.code, "message": exc.message, "details": exc.details},
            )
            return

        full_text = "".join(accumulated)
        duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
        tok_count = completion_tokens if completion_tokens is not None else len(accumulated)
        tps = round(tok_count / (duration_ms / 1000.0), 2) if duration_ms > 0 and tok_count > 0 else None

        if save_to_session and (full_text or finish_reason != "error"):
            self.context_manager.append_message(session.session_id, "user", user_text)
            self.context_manager.append_message(
                session.session_id,
                "assistant",
                full_text,
                metadata={
                    "model_id": loaded.model_id,
                    "runtime": loaded.runtime_name,
                    "finish_reason": finish_reason,
                    "duration_ms": duration_ms,
                },
            )

        yield format_sse(
            "done",
            {
                "session_id": session.session_id,
                "model_id": loaded.model_id,
                "runtime": loaded.runtime_name,
                "finish_reason": finish_reason,
                "reply": full_text,
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                },
                "metrics": {
                    "duration_ms": duration_ms,
                    "tokens_per_second": tps,
                },
                "generated_by_local_model": True,
                "cloud_fallback_used": False,
            },
        )
