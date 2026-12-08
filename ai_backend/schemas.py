"""Pydantic v2 request and response schemas for the FastAPI AI backend."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class LoadModelRequest(BaseModel):
    model_id: str = Field(..., min_length=1, max_length=260, description="Relative path to a .gguf file inside models_dir.")
    runtime: Optional[Literal["auto", "llama_cpp", "llama_server"]] = Field(
        default=None,
        description="Override inference runtime (defaults to backend config).",
    )
    n_ctx: Optional[int] = Field(default=None, ge=512, le=16384, description="Context window length in tokens.")
    n_threads: Optional[int] = Field(default=None, ge=1, le=64, description="CPU threads for inference.")
    n_batch: Optional[int] = Field(default=None, ge=32, le=2048, description="Prompt batch size.")
    n_gpu_layers: Optional[int] = Field(default=None, ge=0, le=200, description="GPU offload layers (0 for CPU-only).")
    chat_format: Optional[str] = Field(default=None, max_length=64, description="Optional llama.cpp chat template override.")
    force: bool = Field(default=False, description="Bypass available RAM safety warning if set to true.")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=32000, description="User prompt for the local language model.")
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
        description="Optional conversation session identifier.",
    )
    system_prompt: Optional[str] = Field(default=None, max_length=8000, description="Optional system prompt override.")
    context_blocks: Optional[List[str]] = Field(
        default=None,
        max_length=12,
        description="Optional supporting local context snippets (knowledge/memory).",
    )
    max_tokens: Optional[int] = Field(default=None, ge=1, le=4096)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    top_p: Optional[float] = Field(default=None, ge=0.05, le=1.0)
    repeat_penalty: Optional[float] = Field(default=None, ge=0.8, le=2.0)
    stop: Optional[List[str]] = Field(default=None, max_length=8)
    seed: Optional[int] = Field(default=None)
    save_to_session: bool = Field(default=True)


class CreateConversationRequest(BaseModel):
    session_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
    )
    system_prompt: Optional[str] = Field(default=None, max_length=8000)
